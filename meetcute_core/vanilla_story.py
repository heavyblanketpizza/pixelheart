"""Read locally owned vanilla scenes as attributed, editable adaptation drafts.

Original scripts never become executable project data. Only a bounded subset of
linear commands is projected; source text, conditions and dependencies survive
in provenance. No downloaded or bundled game text, reflection, or game execution.
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass as _dataclass, field
import hashlib
import json
import re
from typing import Any, cast
import uuid

from .event_assets import (
    CutsceneMap,
    EventAssetPack,
    FrameStep,
    TempActorSheet,
    TempActorSubtype,
    TileLayerName,
)
from .game_scene_assets import content_root, stat_key
from .local_templates import _safe_path, _read_bounded, _check_cancelled
from .locations import location_name
from .story import (
    ActorFx,
    ActorMotion,
    ActorPlacement,
    AmbientMood,
    Beat,
    BranchOption,
    CameraAction,
    CameraStart,
    ChoiceAnchor,
    ChoiceBranch,
    DialogueAnchor,
    EMOTES,
    EndBehavior,
    EventAftermath,
    EventCategory,
    EventTrigger,
    FadeAnchor,
    MapRef,
    MoodAudioAction,
    OutfitAction,
    PauseAnchor,
    PropAction,
    PropPresetKind,
    QuickReplyOption,
    RawCommand,
    RelationshipGate,
    SEASON_CHOICES,
    SceneCut,
    SceneTransition,
    SeasonChoice,
    SpriteAction,
    StoryEffect,
    StoryEvent,
    StoryNotes,
    TileAction,
    WEEKDAY_CHOICES,
    WaitMotionAnchor,
    WalkAction,
    Waypoint,
    WeatherChoice,
    WeekdayChoice,
    new_beat,
    new_event,
    new_planned_effect,
    new_relationship,
    structure_issues,
)
from .story_planning import new_chapter, normalize_storyline, _check_character, _valid_text
from .xnb_preview import string_dictionary, XnbError, MAX_PACKED

VANILLA_NPCS = {name.lower(): {'name': name} for name in (
    'Abigail', 'Alex', 'Elliott', 'Emily', 'Haley', 'Harvey',
    'Leah', 'Maru', 'Penny', 'Sam', 'Sebastian', 'Shane')}
_MAX_FILES = 128
_MAX_ENTRIES = 4096
_MAX_TEXT = 16 * 1024 * 1024
_MAX_REFERENCE = 2 * 1024 * 1024
_CATALOG_CACHE = OrderedDict()
_ACTOR = re.compile(r'[A-Za-z][A-Za-z0-9_.-]{0,191}\Z')


_DISPATCH = {
    ('cutscene', 'bandFork'): ('Temp', ('poppy', 'heavy', 'techno', 'honkytonk')),
    ('question', 'chooseCharacter'): ('SebastianRoom', ('warrior', 'healer')),
    ('question', 'haleyDarkRoom'): ('Temp', ('decorate', 'leave')),
}
_RELATIONSHIP_SCENES = {('emily', 'ManorHouse', '2123243')}
_OPTIONAL_SCENES = {('emily', 'Farm', '992559')}
_ADAPTATION = ('Review this vanilla adaptation against its original conditions, camera, commands, choices, '
               'mail and follow-up effects. Implement supported behavior or explicitly omit the remaining '
               'effects before marking this event ready. The preserved source is reference only.')


class VanillaStoryError(ValueError):
    """A local source or selected adaptation cannot be loaded safely."""

    def __init__(self, message, *, issues=None):
        self.issues = deepcopy(issues or [])
        super().__init__(message)


def _stable(*parts):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(['pixelheart:vanilla:1', *parts], ensure_ascii=False)))


def clear_vanilla_cache():
    _CATALOG_CACHE.clear()


def _split(value, delimiter='/'):
    """Separate script commands/conditions, respecting quoted dialogue slashes."""
    result, start, quoted, escaped = [], 0, False, False
    for index, char in enumerate(value):
        if char == '"' and not escaped:
            quoted = not quoted
        if char == delimiter and not quoted:
            result.append(value[start:index])
            start = index + 1
        escaped = char == '\\' and not escaped
    if quoted:
        raise VanillaStoryError('Unbalanced quotes: the source remains reference only.')
    result.append(value[start:])
    return result


def _tokens(value):
    result, index = [], 0
    while index < len(value):
        if value[index].isspace():
            index += 1
            continue
        start = index
        if value[index] == '"':
            index += 1
            start = index
            while index < len(value):
                if value[index] == '"' and (index == start or value[index - 1] != '\\'):
                    break
                index += 1
            if index == len(value):
                return []
            result.append(value[start:index])
            index += 1
            if index < len(value) and not value[index].isspace():
                return []
        else:
            while index < len(value) and not value[index].isspace():
                index += 1
            result.append(value[start:index])
    return result


def _number(value):
    return int(value) if re.fullmatch(r'-?\d{1,9}', value) else None


def _header(parts, seed):
    if len(parts) < 3:
        return [], None, None, 0
    camera, cast = _tokens(parts[1]), _tokens(parts[2])
    if len(camera) != 2 or any(_number(v) is None for v in camera) or not cast or len(cast) % 4 or len(cast) > 1024:
        return [], None, None, 0
    actors = []
    for index in range(0, len(cast), 4):
        name, x, y, facing = cast[index:index + 4]
        values = [_number(v) for v in (x, y, facing)]
        if not _ACTOR.fullmatch(name) or None in values or values[2] not in range(4):
            return [], None, None, 0
        actors.append({'id': _stable(seed, 'actor', index), 'name': name,
                       'x': values[0], 'y': values[1], 'facing': values[2]})
    return actors, [int(v) for v in camera], parts[0], 3


def _conditions(key):
    try:
        parts = _split(key)
    except VanillaStoryError:
        return key, []
    return parts[0], [_tokens(part) for part in parts[1:]]


def _references(clauses):
    return [values[1:] for values in clauses if values and values[0] in ('e', 'SawEvent') and len(values) > 1]


def _facts(row, name):
    points, other, spouse, dating = [], False, False, False
    for values in row['conditions']:
        if not values:
            continue
        if values[0] in ('f', 'Friendship'):
            for index in range(1, len(values) - 1, 2):
                npc, amount = values[index:index + 2]
                if npc == name and _number(amount) is not None:
                    points.append(int(amount))
                elif npc != name:
                    other = True
        if values[0] in ('O', 'Spouse') and values[1:] == [name]:
            spouse = True
        if values[0] in ('D', 'Dating') and values[1:] == [name]:
            dating = True
    hearts = max(points) / 250 if points else None
    if hearts is not None and hearts.is_integer():
        hearts = int(hearts)
    phase = 'married' if spouse else 'dating' if dating or hearts is not None and hearts >= 10 else 'friendship' if points else 'any'
    return hearts, phase, bool(points or spouse or dating), other


def _catalog(game_root, cancelled):
    _check_cancelled(cancelled)
    root = content_root(game_root)
    folder = _safe_path(root, 'Data/Events', directory=True)
    if folder is None:
        raise VanillaStoryError('This installation has no Data/Events assets.')
    paths = []
    for index, path in enumerate(folder.iterdir()):
        if index >= 2048:
            raise VanillaStoryError('The event folder exceeds the supported file limit.')
        if path.suffix.lower() == '.xnb' and re.fullmatch(r'[A-Za-z0-9_-]+', path.stem):
            checked = _safe_path(root, path.relative_to(root))
            if checked is not None:
                paths.append(checked)
    if not paths or len(paths) > _MAX_FILES:
        raise VanillaStoryError('Use an installation with 1–128 base event assets.')
    paths.sort()
    keys = tuple(stat_key(root, path) for path in paths)
    cached = _CATALOG_CACHE.get(keys)
    if cached is not None:
        _, sources = cached
        for path, source in zip(paths, sources):
            payload = _read_bounded(root, path, MAX_PACKED, cancelled)
            if hashlib.sha256(payload).hexdigest() != source['sha256']:
                break
        else:
            return cached
    rows, total, source_assets = [], 0, []
    for path, key in zip(paths, keys):
        _check_cancelled(cancelled)
        payload = _read_bounded(root, path, MAX_PACKED, cancelled)
        values = string_dictionary(payload, maximum=_MAX_ENTRIES)
        if key != stat_key(root, path):
            raise VanillaStoryError('An event asset changed while loading. Please retry.')
        digest = hashlib.sha256(payload).hexdigest()
        asset = 'Data/Events/' + path.stem
        source_assets.append({'asset': asset, 'sha256': digest})
        for event_key, script in values.items():
            _check_cancelled(cancelled)
            total += len(event_key.encode('utf-8')) + len(script.encode('utf-8'))
            if total > _MAX_TEXT or len(rows) >= _MAX_ENTRIES:
                raise VanillaStoryError('The event catalog exceeds the supported size limit.')
            if not _valid_text(event_key, 65536) or not _valid_text(script, 65536):
                raise VanillaStoryError('An event contains invalid or oversized source text.')
            event_id, conditions = _conditions(event_key)
            seed = asset + '\x00' + event_key
            parse_warning = None
            try:
                parts = _split(script)
            except VanillaStoryError as exc:
                parts, parse_warning = [], str(exc)
            actors, camera, music, offset = _header(parts, seed)
            commands = [_tokens(part) for part in parts[offset:]]
            branches, dispatches = [], []
            for command in commands:
                if command and command[0] == 'fork' and len(command) in (2, 3):
                    branches.append(command[-1])
                elif len(command) == 2 and command[0] == 'switchEvent':
                    branches.append(command[1])
                if len(command) >= 2 and tuple(command[:2]) in _DISPATCH:
                    dispatches.append(_DISPATCH[tuple(command[:2])])
            rows.append({'asset': asset, 'location': path.stem, 'event_id': event_id,
                         'event_key': event_key, 'script': script, 'conditions': conditions,
                         'parts': parts, 'commands': commands, 'offset': offset, 'actors': actors,
                         'camera': camera, 'music': music, 'branches': branches,
                         'dispatches': dispatches,
                         'parse_warning': parse_warning, 'sha256': digest})
    result = (rows, source_assets)
    _CATALOG_CACHE[keys] = result
    while len(_CATALOG_CACHE) > 1:
        _CATALOG_CACHE.popitem(last=False)
    return result


def _safe_dialogue(text):
    if not text.strip() or not _valid_text(text, 8000):
        return False
    if any(value in text for value in ('"', '\\', '{{', '}}', '[', ']')) or any(ord(c) < 32 and c not in '\r\n\t' for c in text):
        return False
    if any(tag not in {'h', 's', 'a', 'u', 'l', 'b'} and not tag.isdecimal() for tag in re.findall(r'\$([A-Za-z]+|[0-9]+)', text)):
        return False
    if re.search(r'%(?:fork|revealtaste)', text, re.IGNORECASE):
        return False
    return not any(m.end() < len(text) and text[m.end()] not in '#\r\n' for m in re.finditer(r'\$[0-9]+', text))


def _project(row, npc, entry_key, hearts):
    event = new_event()
    event.update(id=_stable(entry_key, 'preview'),
                 location=row['location'], hearts=hearts if type(hearts) is int and 0 <= hearts <= 14 else 0,
                 description='Adapted from a locally supplied Stardew Valley scene. Read the preserved source before rewriting.')
    story = event['story']
    story.update(stage='outline', actors=[], beats=[], music='none', relationship='any')
    warnings = ['This is an adaptation draft, not an exact recreation. Source conditions and effects require review.',
                'The original camera is retained in the reference; the editor uses the NPC starting tile.']
    if hearts is not None and (type(hearts) is not int or not 0 <= hearts <= 14):
        warnings.append(f'The original threshold is {hearts:g} hearts; it cannot be represented exactly. Draft hearts are 0.')
    if row['parse_warning']:
        warnings.append(row['parse_warning'])
    if not row['offset']:
        warnings.append('This is a branch or manual script without a complete scene header; use its original parent context.')
    if row['music'] and re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}', row['music']):
        story['music'] = row['music']
    names = set()
    for actor in row['actors']:
        if len(story['actors']) < 16 and actor['name'] not in names and all(0 <= actor[axis] <= 1000 for axis in ('x', 'y')):
            story['actors'].append(deepcopy(actor))
            names.add(actor['name'])
        else:
            warnings.append('Off-screen, duplicate or excess source actors remain in the reference; their editable staging needs review.')


    unconverted_conditions = []
    predecessors = _references(row['conditions'])
    condition_counts = {}
    for values in row['conditions']:
        if values:
            field = {'t': 'time', 'Time': 'time', 'w': 'weather', 'Weather': 'weather', 'Season': 'season'}.get(values[0])
            if field:
                condition_counts[field] = condition_counts.get(field, 0) + 1
    for values in row['conditions']:
        if not values:
            unconverted_conditions.append('(unparsed condition)')
            continue
        command, args = values[0], values[1:]
        if command in ('f', 'Friendship') and len(args) == 2 and args[0] == npc['name'] and type(hearts) is int and 0 <= hearts <= 14:
            continue
        if command in ('t', 'Time') and condition_counts['time'] == 1 and len(args) == 2 and all(_number(v) is not None for v in args):
            start, end = map(int, args)
            if 600 <= start <= end <= 2600 and all(v % 100 < 60 and v % 10 == 0 for v in (start, end)):
                story.update(time_start=start, time_end=end)
                continue
        if command in ('w', 'Weather') and condition_counts['weather'] == 1 and args in (['sunny'], ['rainy']):
            story['weather'] = args[0]
            continue
        if command == 'Season' and condition_counts['season'] == 1 and len(args) == 1 and args[0] in ('spring', 'summer', 'fall', 'winter'):
            story['season'] = args[0]
            continue
        if command in ('e', 'SawEvent'):
            continue
        unconverted_conditions.append(' '.join(values))
    if unconverted_conditions:
        warnings.append('Conditions retained for manual review: ' + '; '.join(unconverted_conditions))
    if any(values and values[0] in ('O', 'Spouse') for values in row['conditions']):
        warnings.append('The original Spouse condition includes engagement or marriage; the suggested married chapter does not change draft relationship access.')
    if predecessors:
        warnings.append('Event-seen conditions are source dependencies. Only one unambiguous selected predecessor can become an editor link.')


    source_names = {actor['name'] for actor in row['actors']}
    transcript, unsupported, blocked, positions = [], set(), not bool(row['offset']), {a['name']: [a['x'], a['y']] for a in story['actors']}
    omitted_linear = {'skippable', 'faceDirection', 'showFrame', 'stopAnimation', 'playSound', 'stopMusic',
                'playMusic', 'viewport', 'globalFade', 'fade', 'screenFlash', 'textAboveHead', 'shake',
                'animate', 'positionOffset', 'jump', 'eyes', 'farmerEat', 'farmerAnimation', 'tossItem',
                'specificTemporarySprite', 'ambientLight', 'addLantern', 'makeInvisible', 'makeVisible',
                'addConversationTopic', 'addWorldState', 'removeWorldState', 'mail', 'addMailReceived',
                'addQuest', 'removeQuest', 'speed', 'changeMapTile', 'changeSprite', 'bgColor', 'swimming'}
    for index, (part, values) in enumerate(zip(row['parts'][row['offset']:], row['commands'])):
        if not values:
            transcript.append('[Unparsed source segment; see original script.]')
            blocked = True
            continue
        command, args = values[0], values[1:]
        if command == 'speak' and len(args) == 2:
            transcript.append(args[0] + ': ' + args[1])
        elif command == 'message' and len(args) == 1:
            transcript.append('Narration: ' + args[0])
        elif command in ('question', 'quickQuestion'):
            transcript.append('Choice: ' + ' '.join(args))
        elif command in ('fork', 'switchEvent'):
            transcript.append('Branch reference: ' + ' '.join(args))
        elif command in ('changeLocation', 'changeToTemporaryMap'):
            transcript.append('Scene changes to ' + ' '.join(args))
        elif command == 'cutscene':
            transcript.append('Game-controlled scene: ' + ' '.join(args))
        elif command in ('friendship', 'mail', 'addMailReceived', 'addConversationTopic', 'addWorldState'):
            transcript.append('Effect reference: ' + ' '.join(values))
        elif command == 'end' and len(args) >= 3 and args[0] == 'dialogue':
            transcript.append(args[1] + ' (after scene): ' + ' '.join(args[2:]))
        if blocked:
            continue
        beat = None
        if command == 'speak' and len(args) == 2 and args[0] in source_names and _safe_dialogue(args[1]):
            beat = new_beat('dialogue')
            beat.update(actor=args[0], text=args[1])
        elif command == 'message' and len(args) == 1 and 'farmer' in source_names and _safe_dialogue(args[0]):
            beat = new_beat('dialogue')
            beat.update(actor='farmer', text=args[0], source_narration=True)
        elif command == 'pause' and len(args) == 1 and _number(args[0]) is not None and 1 <= int(args[0]) <= 60000:
            beat = new_beat('pause')
            beat['duration'] = int(args[0])
        elif command == 'emote' and len(args) == 2 and args[0] in source_names and _number(args[1]) in EMOTES:
            beat = new_beat('emote')
            beat.update(actor=args[0], emote=int(args[1]))
        elif command == 'friendship' and len(args) == 2 and args[0] in source_names and args[0] != 'farmer' and _number(args[1]) is not None and -1000 <= int(args[1]) <= 1000:
            beat = new_beat('friendship')
            beat.update(actor=args[0], amount=int(args[1]))
        elif command == 'move' and len(args) == 4 and args[0] in positions and all(_number(v) is not None for v in args[1:]):
            x, y, facing = map(int, args[1:])
            end = [positions[args[0]][0] + x, positions[args[0]][1] + y]
            if -100 <= x <= 100 and -100 <= y <= 100 and (x == 0) != (y == 0) and facing in range(4) and all(0 <= v <= 1000 for v in end):
                beat = new_beat('move')
                beat.update(actor=args[0], x=x, y=y, facing=facing)
                positions[args[0]] = end
        elif command == 'end' and not args:
            blocked = True
            continue
        elif command == 'warp' and len(args) in (3, 4) and args[0] in source_names and all(_number(v) is not None for v in args[1:]):



            positions.pop(args[0], None)
            unsupported.add(command)
            continue
        if beat is None and command == 'move' and len(args) == 4 and args[0] in source_names and all(_number(v) is not None for v in args[1:]) and int(args[3]) in range(4):




            positions.pop(args[0], None)
            unsupported.add(command)
            continue
        if beat is not None and len(story['beats']) < 200:
            beat['id'] = _stable(entry_key, 'beat', index)
            story['beats'].append(beat)
        else:
            unsupported.add(command)





            if command not in omitted_linear:
                blocked = True
                warnings.append(f'Editable beats stop before command {index + 1} ({command}); later commands remain reference only.')
    if unsupported:
        warnings.append('Commands requiring review: ' + ', '.join(sorted(unsupported)))
    if not row['parts']:
        transcript = [row['script']]
    story['planned_effects'] = [new_planned_effect(_ADAPTATION)]
    story['planned_effects'][0]['id'] = _stable(entry_key, 'adaptation-review')
    return event, '\n'.join(transcript), list(dict.fromkeys(warnings))


def load_vanilla_story(template_id, game_root, *, cancelled=None):
    """Return all discovered relationship scenes and optional cast appearances.

    The base-language Data/Events files are inspected, including dependencies and
    branch scripts. Hardcoded scenes, mail text, recipes and dynamic game effects
    are not reconstructed. Discovery describes the installed files, not a promise
    that every narrative moment in the game is a Data/Events entry.
    """
    if not isinstance(template_id, str) or template_id not in VANILLA_NPCS:
        raise VanillaStoryError('Choose one of the twelve vanilla romanceable NPCs.')
    try:
        rows, assets = _catalog(game_root, cancelled)
    except (OSError, XnbError, RuntimeError) as exc:
        raise VanillaStoryError(str(exc)) from exc
    npc = {'id': template_id, **VANILLA_NPCS[template_id]}
    name = npc['name']
    ids, selected, facts = {}, {}, {}
    for index, row in enumerate(rows):
        ids.setdefault(row['event_id'], []).append(index)
        hearts, phase, direct, shared = _facts(row, name)
        facts[index] = hearts, phase
        if (template_id, row['location'], row['event_id']) in _OPTIONAL_SCENES:
            selected[index] = 'appearance'
        elif direct:
            selected[index] = 'appearance' if shared else 'heart_event'
        elif (template_id, row['location'], row['event_id']) in _RELATIONSHIP_SCENES and any(a['name'] == name for a in row['actors']):
            selected[index] = 'continuation'
        elif any(a['name'] == name for a in row['actors']):
            selected[index] = 'appearance'


    core = {index for index, category in selected.items() if category != 'appearance'}
    forward = set(core)

    def branch_matches(row):
        matches = []
        for target in row['branches']:
            candidates = ids.get(target, [])


            destinations = [c[1] for c in row['commands'] if len(c) >= 2 and c[0] in ('changeLocation', 'changeToTemporaryMap')]
            locations = ['Temp' if any(c[0] == 'changeToTemporaryMap' for c in row['commands'] if c) else '', *destinations, row['location']]
            scoped = next(([i for i in candidates if rows[i]['location'] == location] for location in locations
                           if any(rows[i]['location'] == location for i in candidates)), candidates)
            matches.extend(scoped)
        for location, targets in row['dispatches']:
            matches.extend(i for target in targets for i in ids.get(target, []) if rows[i]['location'] == location)
        return matches
    while True:
        _check_cancelled(cancelled)
        additions = set()
        core_ids = {rows[index]['event_id'] for index in forward}
        for index in list(core):
            row = rows[index]
            for match in branch_matches(row):
                selected[match] = 'branch'
                additions.add(match)
            for group in _references(row['conditions']):
                for target in group:
                    for match in ids.get(target, []):
                        if match not in core:
                            selected[match] = 'continuation'
                            additions.add(match)
        for index, row in enumerate(rows):
            if index not in core and any(core_ids.intersection(group) for group in _references(row['conditions'])):
                _, _, _, shared = _facts(row, name)


                foreign = any(v and v[0] in ('f', 'Friendship') and name not in v[1::2] for v in row['conditions'])
                if not foreign and not shared and (template_id, row['location'], row['event_id']) not in _OPTIONAL_SCENES:
                    selected[index] = 'continuation'
                    additions.add(index)
                    forward.add(index)
        new = additions - core
        if not new:
            break
        core.update(new)


    for index in list(selected):
        for match in branch_matches(rows[index]):
            selected.setdefault(match, 'branch')

    def related_scripts(index):
        seen, pending = {index}, list(branch_matches(rows[index]))
        related, size = [], 0
        while pending:
            _check_cancelled(cancelled)
            target = pending.pop()
            if target in seen:
                continue
            seen.add(target)
            row = rows[target]
            size += len(row['script'].encode('utf-8')) + len(row['event_key'].encode('utf-8'))
            if size > _MAX_REFERENCE:
                raise VanillaStoryError('One scene has too much related script text to preserve safely. Select a smaller source catalog.')
            related.append({field: row[field] for field in ('asset', 'event_id', 'event_key', 'script', 'location')})
            pending.extend(branch_matches(row))
        return sorted(related, key=lambda row: (row['asset'], row['event_key']))

    events, reference_bytes = [], 0
    for index, category in selected.items():
        _check_cancelled(cancelled)
        row = rows[index]
        hearts, phase = facts[index]
        key = _stable(template_id, row['asset'], row['event_key'])
        event, transcript, warnings = _project(row, npc, key, hearts)
        dependencies = [{'kind': 'seen', 'event_ids': group, 'operator': 'or' if len(group) > 1 else 'single'}
                        for group in _references(row['conditions'])]
        dependencies.extend({'kind': 'branch', 'event_ids': [target]} for target in row['branches'])
        dependencies.extend({'kind': 'runtime_dispatch', 'location': location, 'event_ids': list(targets)}
                            for location, targets in row['dispatches'])
        for dependency in dependencies:
            for target in dependency['event_ids']:
                if target not in ids:
                    warnings.append(f'Source dependency {target} is absent from Data/Events; it may be supplied by mail or game logic.')
                elif len(ids[target]) > 1:
                    warnings.append(f'Source dependency {target} has multiple condition variants; no single automatic link is assumed.')
        source = {'game': 'Stardew Valley', 'asset': row['asset'], 'locale': 'default',
                  'game_version': None, 'sha256': row['sha256'], 'format': 'XNB String/String',
                  'attribution': 'Stardew Valley / ConcernedApe — locally supplied reference'}
        optional = index not in core or category in ('appearance', 'branch')
        label = f'{hearts:g} hearts' if hearts is not None else 'Branch' if category == 'branch' else 'Appearance' if category == 'appearance' else 'Follow-up'
        event['name'] = f'{label} · {location_name(row["location"])}'[:100]
        suggested_hearts = None
        if hearts is None and category not in ('appearance', 'branch'):
            if (template_id, row['location'], row['event_id']) in _RELATIONSHIP_SCENES:
                suggested_hearts = 8
            elif phase == 'married':
                suggested_hearts = 14
            elif phase == 'dating':
                suggested_hearts = 10
        if suggested_hearts is not None:
            warnings.append(f'This key has no friendship threshold. The {suggested_hearts}-heart chapter suggestion is planning only; draft access stays at 0 hearts.')
        phase_basis = 'source relationship condition' if any(v and v[0] in ('O', 'Spouse', 'D', 'Dating') and v[1:] == [name] for v in row['conditions']) else 'suggested chapter phase'
        provenance = {**source, 'npc': deepcopy(npc), 'entry_key': key, 'event_id': row['event_id'],
                      'event_key': row['event_key'], 'script': row['script'], 'location': row['location'],
                      'hearts': hearts, 'phase': phase, 'category': category, 'optional': optional,
                      'actors': deepcopy(row['actors']), 'camera': deepcopy(row['camera']), 'music': row['music'],
                      'transcript': transcript, 'warnings': warnings, 'dependencies': dependencies,
                      'suggested_hearts': suggested_hearts, 'phase_basis': phase_basis,
                      'related_scripts': related_scripts(index)}
        reference_bytes += len(json.dumps(provenance, ensure_ascii=False).encode('utf-8'))
        if reference_bytes > _MAX_TEXT:
            raise VanillaStoryError('The selected NPC has too much repeated reference data to preserve safely.')
        event['story']['vanilla_source'] = deepcopy(provenance)
        events.append({'key': key, 'event_id': row['event_id'], 'event_key': row['event_key'],
                       'script': row['script'], 'location': row['location'], 'hearts': hearts, 'phase': phase,
                       'suggested_hearts': suggested_hearts,
                       'category': category, 'optional': optional, 'event': event, 'transcript': transcript,
                       'warnings': warnings, 'source': source, 'dependencies': dependencies,
                       'source_event': {'location': row['location'], 'story': {'actors': deepcopy(row['actors']),
                                          'season': event['story']['season'], 'music': row['music'] or 'none'}}})
    events.sort(key=lambda item: (item['optional'], item['hearts'] if item['hearts'] is not None else 99,
                                  item['location'], item['event_key']))
    return {'npc': npc, 'events': events,
            'source': {'game': 'Stardew Valley', 'locale': 'default', 'game_version': None,
                       'assets': deepcopy(assets), 'asset_count': len(assets),
                       'attribution': 'Stardew Valley / ConcernedApe — locally supplied reference',
                       'limitations': 'Base Data/Events only. Mail, recipes, hardcoded scenes, temporary maps and dynamic effects may require manual adaptation.'}}


def _source_size(source, entry, npc):
    if not isinstance(source, dict) or source.get('entry_key') != entry['key'] or source.get('npc') != npc:
        raise VanillaStoryError('A selected scene has missing or mismatched original provenance.')
    for field, maximum in (('script', 65536), ('event_key', 65536), ('event_id', 65536), ('location', 80)):
        if not _valid_text(source.get(field), maximum) or source[field] != entry.get(field):
            raise VanillaStoryError('The original scene reference is invalid or no longer matches the selected source.')
    if not _valid_text(source.get('transcript'), 131072):
        raise VanillaStoryError('The source transcript is invalid or oversized.')
    actors = source.get('actors')
    if not isinstance(actors, list) or len(actors) > 256:
        raise VanillaStoryError('The original cast is invalid or oversized.')
    for actor in actors:
        if (not isinstance(actor, dict) or not _valid_text(actor.get('name'), 192)
                or any(type(actor.get(axis)) is not int or abs(actor[axis]) > 999999999 for axis in ('x', 'y'))
                or type(actor.get('facing')) is not int or actor['facing'] not in range(4)):
            raise VanillaStoryError('The original cast contains invalid staging.')
    related = source.get('related_scripts', [])
    if not isinstance(related, list) or len(related) > _MAX_ENTRIES or any(
            not isinstance(row, dict) or any(not _valid_text(row.get(field), maximum)
                for field, maximum in (('asset', 256), ('event_id', 65536), ('event_key', 65536), ('script', 65536), ('location', 80)))
            for row in related):
        raise VanillaStoryError('The related original scripts are invalid or oversized.')
    try:
        size = len(json.dumps(source, ensure_ascii=False, allow_nan=False).encode('utf-8'))
    except (TypeError, ValueError, RecursionError, UnicodeError) as exc:
        raise VanillaStoryError('The source reference must contain valid JSON data.') from exc
    if size > _MAX_REFERENCE:
        raise VanillaStoryError('The source reference exceeds the supported size limit.')
    return size


def apply_vanilla_story(character, bundle, event_keys, *, replace_starter=False):
    """Append selected drafts atomically, preserving authored data and identity."""
    _check_character(character)
    if (not isinstance(bundle, dict) or not isinstance(bundle.get('npc'), dict)
            or not isinstance(bundle['npc'].get('id'), str) or bundle['npc']['id'] not in VANILLA_NPCS):
        raise VanillaStoryError('Choose a loaded vanilla NPC template.')
    npc = bundle['npc']
    if npc.get('name') != VANILLA_NPCS[npc['id']]['name']:
        raise VanillaStoryError('The source NPC identity is invalid.')
    rows = bundle.get('events')
    if not isinstance(rows, list) or len(rows) > _MAX_ENTRIES or any(not isinstance(row, dict) or not row.get('key') or not _valid_text(row.get('key'), 100) for row in rows):
        raise VanillaStoryError('The template has invalid event entries.')
    by_key = {row['key']: row for row in rows}
    if any(any(not _valid_text(row.get(field), maximum) for field, maximum in
                   (('event_id', 65536), ('event_key', 65536), ('script', 65536), ('location', 80))) for row in rows):
        raise VanillaStoryError('The template has invalid original event references.')
    if len(by_key) != len(rows) or not isinstance(event_keys, (list, tuple)) or any(not isinstance(key, str) or key not in by_key for key in event_keys):
        raise VanillaStoryError('Choose valid, unique source events from this template.')
    chosen = list(dict.fromkeys(event_keys))
    if not chosen:
        return deepcopy(character)
    result = deepcopy(character)
    if replace_starter:
        from .projects import clear_story_starter
        result = clear_story_starter(result)
    identity = result.get('id') or result.get('internal_name') or 'character'
    if not _valid_text(identity, 192):
        raise VanillaStoryError('Save a stable character identity before importing.')
    result.setdefault('events', [])
    result.setdefault('relationships', [])
    result['storyline'] = normalize_storyline(result.get('storyline'))
    existing = {}
    for event in result['events']:
        source = event.get('story', {}).get('vanilla_source', {})
        if isinstance(source, dict) and isinstance(source.get('entry_key'), str):
            if not isinstance(event.get('id'), str):
                raise VanillaStoryError('An existing imported scene needs a stable ID before importing again.')
            existing[source['entry_key']] = event['id']
    event_ids = {event.get('id') for event in result['events']}
    chapter_ids = {chapter.get('id') for chapter in result['storyline']['chapters']}
    arc_id = _stable(identity, npc['id'], 'arc')
    existing_arc = next((arc for arc in result['relationships'] if arc.get('id') == arc_id), None)
    if existing_arc is not None and existing_arc.get('story', {}).get('vanilla_npc') != npc['id']:
        raise VanillaStoryError('An authored arc already uses the template identity.')
    additions, reference_bytes = [], 0
    for key in chosen:
        if key in existing:
            continue
        entry = by_key[key]
        event = deepcopy(entry.get('event'))
        if not isinstance(event, dict) or structure_issues(event) or not isinstance(event.get('story'), dict):
            raise VanillaStoryError('A selected editable draft has invalid authoring data.')
        source = event['story'].get('vanilla_source')
        reference_bytes += _source_size(source, entry, npc)
        if reference_bytes > _MAX_TEXT:
            raise VanillaStoryError('The selected scenes exceed the total reference size limit.')
        event_id, chapter_id = _stable(identity, key, 'event'), _stable(identity, key, 'chapter')
        if event_id in event_ids or chapter_id in chapter_ids:
            raise VanillaStoryError('An authored record already uses a selected template identity.')
        event.update(id=event_id)
        story = event['story']
        story.update(stage='outline', relationship_id='', previous_event_id='', arc_ids=[arc_id])
        for actor in story.get('actors', []):
            if actor['name'] == npc['name']:
                actor['name'] = '$npc'
        for beat in story.get('beats', []):
            if beat['actor'] == npc['name']:
                beat['actor'] = '$npc'

        guard = new_planned_effect(_ADAPTATION)
        guard['id'] = _stable(event_id, 'adaptation-review')
        story['planned_effects'] = [effect for effect in story.get('planned_effects', [])
                                    if effect.get('description') != _ADAPTATION] + [guard]
        chapter = new_chapter(event['name'])
        suggested = source.get('suggested_hearts')
        chapter.update(id=chapter_id, phase=entry.get('phase', 'any'), hearts=suggested if type(suggested) is int and 0 <= suggested <= 14 else event['hearts'],
                       purpose='Study and adapt the preserved vanilla scene.', arc_ids=[arc_id], event_ids=[event_id])
        additions.append((event, chapter, entry))
        existing[key] = event_id
    if not additions:
        return result
    if len(result['events']) + len(additions) > 100 or len(result['storyline']['chapters']) + len(additions) > 100 or len(result['relationships']) + (existing_arc is None) > 100:
        raise VanillaStoryError('The selected template would exceed the 100-event, chapter or arc limit. Select fewer scenes.')
    if existing_arc is None:
        arc = new_relationship()
        arc.update(id=arc_id, name=f"Inspired by {npc['name']}", description='A local vanilla reference adapted into an original relationship arc.')
        arc['story'].update(stage='outline', target='farmer', vanilla_npc=npc['id'])
        result['relationships'].append(arc)


    source_ids = {}
    for entry in rows:
        source_ids.setdefault(entry.get('event_id'), []).append(entry['key'])
    for event, chapter, entry in additions:
        groups = _references(_conditions(entry['event_key'])[1])
        if len(groups) == 1 and len(groups[0]) == 1:
            matches = source_ids.get(groups[0][0], [])
            if len(matches) == 1 and matches[0] in chosen and matches[0] in existing and existing[matches[0]] != event['id']:
                event['story']['previous_event_id'] = existing[matches[0]]
        result['events'].append(event)
        result['storyline']['chapters'].append(chapter)
    by_id = {event.get('id'): event for event in result['events'] if isinstance(event.get('id'), str)}
    for event, _, _ in additions:
        seen, current = {event['id']}, event['story']['previous_event_id']
        while current and current in by_id:
            if current in seen:
                event['story']['previous_event_id'] = ''
                event['story']['vanilla_source']['warnings'].append('A cyclic source prerequisite was retained as a reference instead of an editor link.')
                break
            seen.add(current)
            current = by_id[current].get('story', {}).get('previous_event_id', '')
    _check_character(result)
    return result


def _vanilla_initialization(character, bundle, event_keys):
    """Build a replacement and its impact together, without mutating inputs."""
    from .life import COLLECTIONS, life_structure_issues

    _check_character(character)
    life = character.get('life', {})
    issues = life_structure_issues(life)
    if issues:
        raise VanillaStoryError('Correct the daily-life data before initializing a story.', issues=issues)
    if not isinstance(event_keys, (list, tuple)) or not event_keys:
        raise VanillaStoryError('Select at least one vanilla scene to initialize the story.')
    replacement = deepcopy(character)
    replacement['events'] = []
    replacement['relationships'] = []
    replacement['storyline'] = normalize_storyline(replacement.get('storyline'))
    replacement['storyline']['chapters'] = []
    replacement['storyline'].pop('starter_origin', None)



    replacement = apply_vanilla_story(replacement, bundle, event_keys)
    old_events = {event.get('id'): event for event in character.get('events', [])
                  if isinstance(event.get('id'), str)}
    new_events = {event['id']: event for event in replacement['events']}
    links, blocked_issues = [], []
    labels = {'dialogues': 'Dialogue', 'routines': 'Routine', 'spouse_dialogue': 'Married dialogue'}
    for kind in COLLECTIONS:
        for index, rule in enumerate(life.get(kind, [])):
            event_id = rule.get('conditions', {}).get('after_event_id', '')
            if not event_id:
                continue
            retained = event_id in new_events
            event = old_events.get(event_id, new_events.get(event_id, {}))
            field = f'life.{kind}.{index}.conditions.after_event_id'
            rule_name, event_name = rule.get('name') or 'Untitled rule', event.get('name') or 'Missing event'
            links.append({'field': field, 'kind': kind, 'rule_name': rule_name,
                          'event_id': event_id, 'event_name': event_name,
                          'enabled': rule.get('enabled', False), 'status': 'retained' if retained else 'blocked'})
            if not retained:
                blocked_issues.append({'level': 'error', 'field': field,
                    'message': f'{labels[kind]} “{rule_name}” follows “{event_name}”, which is absent from the replacement. '
                               'Relink or clear that after-event condition before initializing the story.'})
    warnings = ['The selected scenes replace the current story as drafts. Review their preserved vanilla conditions and effects before making them ready.']
    retained_count = sum(link['status'] == 'retained' for link in links)
    if retained_count:
        warnings.append(f'{retained_count} daily-life link(s) keep their exact event IDs. These events reset to drafts; linked enabled rules need those scenes ready before export.')
    if blocked_issues:
        warnings.append(f'{len(blocked_issues)} daily-life link(s) would lose their event. Initialization is blocked until those links are resolved; no links are cleared automatically.')
    impact = {'npc': deepcopy(bundle['npc']), 'selected_count': len(replacement['events']),
              'replace_counts': {'events': len(character.get('events', [])),
                                 'chapters': len(character.get('storyline', {}).get('chapters', [])),
                                 'relationships': len(character.get('relationships', []))},
              'create_counts': {'events': len(replacement['events']),
                                'chapters': len(replacement['storyline']['chapters']),
                                'relationships': len(replacement['relationships'])},
              'life_links': links, 'blocked': bool(blocked_issues), 'warnings': warnings,
              'issues': blocked_issues}
    return replacement, impact


def preview_vanilla_initialization(character, bundle, event_keys):
    """Report concrete replacement counts and affected Life links, read-only.

    Events, chapters and arcs will be replaced. The character brief, all other
    character fields and unknown storyline extensions survive. Missing target
    IDs block initialization, including links in disabled daily-life rules.
    """
    return _vanilla_initialization(character, bundle, event_keys)[1]


def initialize_vanilla_story(character, bundle, event_keys):
    """Return an explicitly initialized story while preserving nonstory data.

    Recompute impact at application time; a stale UI preview cannot bypass a new
    dependency. No daily-life rule is silently cleared, disabled or retargeted.
    This function never reads or writes a project, artwork, map or export file.
    """
    replacement, impact = _vanilla_initialization(character, bundle, event_keys)
    if impact['blocked']:
        raise VanillaStoryError(' '.join(issue['message'] for issue in impact['issues']), issues=impact['issues'])
    return replacement


_INV_ADV_DIR = {4: 0, 1: 1, 2: 2, 3: 3}
_CSHARP_ONEOFF_COMMANDS = frozenset({
    'updateMinigame', 'playerControl', 'dump', 'awardFestivalPrize',
    'waitForTempSprite', 'farmerAnimation', 'changeYSourceRectOffset',
})
_CSHARP_ONEOFF_QUESTIONS = frozenset({'haleyDarkRoom', 'chooseCharacter', 'shaneCliffs'})
_REUSABLE_SPECIFIC_TEMP_SPRITES = frozenset({'heart', 'swordswipe', 'removeSprite', 'staticSprite'})
_COMPILER_MANAGED_NOOPS = frozenset({'resetVariable', 'null', 'beginSimultaneousCommand', 'endSimultaneousCommand'})


@_dataclass
class VanillaParseStats:
    total_commands: int = 0
    native_commands: int = 0
    compiler_managed_commands: int = 0
    csharp_oneoff_commands: int = 0
    unexpected_raw_commands: int = 0
    unexpected_raw_list: list[str] = field(default_factory=list)
    entries_parsed: int = 0
    branch_count: int = 0

    @property
    def reusable_commands(self) -> int:
        return self.total_commands - self.csharp_oneoff_commands

    @property
    def reusable_native_pct(self) -> float:
        denom = self.reusable_commands
        if denom <= 0:
            return 100.0
        return round(100.0 * (self.native_commands + self.compiler_managed_commands) / denom, 4)


def _v2_split_delimited(value: str, delimiter: str) -> list[str]:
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


def _v2_tokenize(command_text: str) -> list[str]:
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
            tokens.append(''.join(buf))
        else:
            start = i
            while i < n and not command_text[i].isspace():
                i += 1
            tokens.append(command_text[start:i])
    return tokens


def _to_int(value: str, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _to_float(value: str, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _compress_frame_steps(frames: list[int]) -> tuple[FrameStep, ...]:
    if not frames:
        return ()
    steps: list[FrameStep] = []
    cur = frames[0]
    count = 1
    for fr in frames[1:]:
        if fr == cur and count < 60:
            count += 1
        else:
            steps.append(FrameStep(frame=cur, repeat=count))
            cur = fr
            count = 1
    steps.append(FrameStep(frame=cur, repeat=count))
    return tuple(steps)


def _parse_v2_preconditions(event_key: str, *, target_npc: str | None = None) -> tuple[str, int | None, EventTrigger]:
    parts = _v2_split_delimited(event_key, '/')
    eid = parts[0].strip()
    clauses = [_v2_tokenize(p) for p in parts[1:] if p.strip()]

    min_hearts: int | None = None
    min_friendship_points: int | None = None
    extra_friendships: list[tuple[str, int]] = []
    time_start = 600
    time_end = 2400
    seasons: list[str] = []
    excluded_seasons: set[str] = set()
    weathers: list[str] = []
    weekdays: list[str] = []
    excluded_days: set[str] = set()
    relationship: str = 'any'
    not_spouse_npcs: list[str] = []
    min_house_upgrade = 0
    min_year: int | None = None
    max_year: int | None = None
    min_money = 0
    require_spouse_bed = False
    no_festival_within_days: int | None = None
    require_npc_present = False
    required_npcs_present: list[str] = []
    required_npcs_visible: list[str] = []
    exclude_festivals = False
    exclude_passive_festivals: list[str] = []
    prereqs: list[str] = []
    excluded_events: list[str] = []
    req_mail: list[str] = []
    ex_mail: list[str] = []
    req_topics: list[str] = []
    ex_topics: list[str] = []
    req_item = ''
    entry_tiles: list[tuple[int, int]] = []
    chance: float | None = None
    custom_gsq: list[str] = []
    raw_preconditions: list[str] = []
    primary_npc = target_npc
    primary_pts_set = False

    weather_map = {
        'sunny': 'sunny', 'sun': 'sunny',
        'rainy': 'rainy', 'rain': 'rainy',
        'storm': 'storm', 'snow': 'snow',
        'wind': 'wind', 'greenrain': 'green_rain', 'green_rain': 'green_rain',
    }
    day_canon = {d.lower(): d for d in WEEKDAY_CHOICES}
    season_canon = {s.lower(): s for s in SEASON_CHOICES}

    for toks in clauses:
        if not toks:
            continue
        cmd, args = toks[0], toks[1:]
        if cmd in ('f', 'Friendship') and len(args) >= 2:
            for idx in range(0, len(args) - 1, 2):
                npc_name, pts = args[idx], _to_int(args[idx + 1])
                if primary_npc is None:
                    primary_npc = npc_name
                if not primary_pts_set and npc_name == primary_npc:
                    primary_pts_set = True
                    if pts % 250 == 0 and 0 <= pts // 250 <= 14:
                        min_hearts = pts // 250
                    else:
                        min_friendship_points = pts
                        min_hearts = max(0, min(14, pts // 250))
                else:
                    extra_friendships.append((npc_name, pts))
        elif cmd in ('t', 'Time') and len(args) >= 2:
            time_start = max(500, min(2600, _to_int(args[0], 600)))
            time_end = max(500, min(2600, _to_int(args[1], 2400)))
        elif cmd in ('e', 'SawEvent') and args:
            prereqs.extend(args)
        elif cmd in ('k', 'NotSawEvent') and args:
            excluded_events.extend(args)
        elif cmd in ('w', 'Weather') and args:
            for w in args:
                mapped = weather_map.get(w.lower())
                if mapped and mapped not in weathers:
                    weathers.append(mapped)
        elif cmd == 'Season' and args:
            for s in args:
                cs = season_canon.get(s.lower())
                if cs and cs not in seasons:
                    seasons.append(cs)
        elif cmd in ('z', 'NotSeason') and args:
            for s in args:
                cs = season_canon.get(s.lower())
                if cs:
                    excluded_seasons.add(cs)
        elif cmd == 'DayOfWeek' and args:
            for d in args:
                cd = day_canon.get(d.lower())
                if cd and cd not in weekdays:
                    weekdays.append(cd)
        elif cmd in ('d', 'NotDayOfWeek') and args:
            for d in args:
                cd = day_canon.get(d.lower())
                if cd:
                    excluded_days.add(cd)
        elif cmd in ('O', 'Spouse'):
            relationship = 'married'
        elif cmd in ('D', 'Dating'):
            relationship = 'dating'
        elif cmd in ('o', 'NotSpouse') and args:
            for name in args:
                if name not in not_spouse_npcs:
                    not_spouse_npcs.append(name)
        elif cmd in ('p', 'NpcVisibleHere') and args:
            for name in args:
                if name == primary_npc:
                    require_npc_present = True
                if name not in required_npcs_present:
                    required_npcs_present.append(name)
        elif cmd in ('v', 'NpcVisible') and args:
            for name in args:
                if name not in required_npcs_visible:
                    required_npcs_visible.append(name)
        elif cmd in ('n', 'LocalMail') and args:
            req_mail.extend(args)
        elif cmd in ('l', 'NotLocalMail') and args:
            ex_mail.extend(args)
        elif cmd in ('A', 'NotActiveDialogueEvent') and args:
            ex_topics.extend(args)
        elif cmd == 'ActiveDialogueEvent' and args:
            req_topics.extend(args)
        elif cmd in ('L', 'InUpgradedHouse'):
            min_house_upgrade = max(min_house_upgrade, _to_int(args[0], 2) if args else 2)
        elif cmd in ('i', 'HasItem') and args:
            req_item = args[0]
        elif cmd in ('y', 'Year') and args:
            yr = _to_int(args[0], 1)
            if yr == 1:
                min_year = 1
                max_year = 1
            else:
                min_year = yr
        elif cmd in ('B', 'SpouseBed'):
            require_spouse_bed = True
        elif cmd in ('M', 'HasMoney') and args:
            min_money = _to_int(args[0], 0)
        elif cmd in ('U', 'NotUpcomingFestival') and args:
            no_festival_within_days = _to_int(args[0], 1)
        elif cmd in ('F', 'NotFestivalDay'):
            exclude_festivals = True
        elif cmd in ('G', 'GameStateQuery') and args:
            query = ' '.join(args)
            if len(args) == 2 and args[0] == '!IS_PASSIVE_FESTIVAL_TODAY':
                exclude_passive_festivals.append(args[1])
            else:
                custom_gsq.append(query)
        elif cmd in ('a', 'PlayerTile') and len(args) >= 2:
            for idx in range(0, len(args) - 1, 2):
                entry_tiles.append((_to_int(args[idx]), _to_int(args[idx + 1])))
        elif cmd in ('r', 'Random') and args:
            chance = _to_float(args[0], 1.0)
        else:
            raw_preconditions.append(' '.join(toks))

    if excluded_seasons and not seasons:
        seasons = [s for s in SEASON_CHOICES if s not in excluded_seasons]
    if excluded_days and not weekdays:
        weekdays = [d for d in WEEKDAY_CHOICES if d not in excluded_days]
    if relationship == 'any' and len(not_spouse_npcs) == 1 and primary_npc and not_spouse_npcs[0] == primary_npc:
        relationship = 'unmarried'
        not_spouse_npcs = []

    trigger = EventTrigger(
        min_hearts=min_hearts,
        min_friendship_points=min_friendship_points,
        extra_npc_friendships=tuple(extra_friendships),
        time_start=time_start,
        time_end=time_end,
        seasons=cast(tuple[SeasonChoice, ...], tuple(seasons)),
        weathers=cast(tuple[WeatherChoice, ...], tuple(weathers) if weathers else ('any',)),
        weekdays=cast(tuple[WeekdayChoice, ...], tuple(weekdays)),
        relationship=cast(RelationshipGate, relationship),
        not_spouse_npcs=tuple(not_spouse_npcs),
        min_house_upgrade=min_house_upgrade,
        min_year=min_year,
        max_year=max_year,
        min_money=min_money,
        require_spouse_bed=require_spouse_bed,
        no_festival_within_days=no_festival_within_days,
        require_npc_present=require_npc_present,
        required_npcs_present=tuple(required_npcs_present),
        required_npcs_visible=tuple(required_npcs_visible),
        exclude_festivals=exclude_festivals,
        exclude_passive_festivals=tuple(exclude_passive_festivals),
        prerequisite_event_ids=tuple(prereqs),
        excluded_event_ids=tuple(excluded_events),
        required_mail_ids=tuple(req_mail),
        excluded_mail_ids=tuple(ex_mail),
        required_conversation_topics=tuple(req_topics),
        excluded_conversation_topics=tuple(ex_topics),
        required_item_id=req_item,
        entry_tiles=tuple(entry_tiles),
        chance=chance,
        repeat='once',
        custom_gsq=tuple(custom_gsq),
        raw_preconditions=tuple(raw_preconditions),
    )
    hearts = min_hearts if min_hearts is not None else (0 if min_friendship_points is None else min_friendship_points // 250)
    return eid, hearts, trigger


class _VanillaV2Parser:
    """Stateful Stardew 1.6.15 event script -> v2 StoryEvent + EventAssetPack parser."""

    def __init__(
        self,
        location: str,
        event_key: str,
        script: str,
        *,
        events_by_loc: dict[str, dict[str, str]] | None = None,
        target_npc: str | None = None,
        include_branches: bool = True,
    ) -> None:
        self.location = location
        self.event_key = event_key
        self.script = script
        self.events_by_loc = events_by_loc or {}
        self.target_npc = target_npc
        self.include_branches = include_branches

        self.stats = VanillaParseStats()
        self.temp_actors: dict[str, TempActorSheet] = {}
        self.cutscene_maps: dict[str, CutsceneMap] = {}
        self.branches: dict[str, ChoiceBranch] = {}
        self._branch_id_map: dict[tuple[str, str], str] = {}
        self._parsing_stack: set[tuple[str, str]] = set()
        self._seq = 0
        self.skippable = False

    def _next_id(self, prefix: str = 'v2') -> str:
        self._seq += 1
        return f'{prefix}_{self._seq}'

    def _find_entry_script(self, loc: str, target_id: str) -> str | None:
        loc_dict = self.events_by_loc.get(loc)
        if not loc_dict:
            return None
        if target_id in loc_dict:
            return loc_dict[target_id]
        for k, v in loc_dict.items():
            if k.split('/', 1)[0] == target_id:
                return v
        return None

    def _ensure_temp_actor(self, tex: str, fw: int, fh: int, breather: bool, subtype_raw: str) -> TempActorSheet:
        sub_low = subtype_raw.lower()
        subtype: TempActorSubtype = 'animal' if sub_low == 'animal' else 'monster' if sub_low == 'monster' else 'character'
        slug_clean = tex.strip()
        key = f'{subtype}:{slug_clean}:{fw}x{fh}'
        if key not in self.temp_actors:
            tid = f'ta_{len(self.temp_actors) + 1}_{re.sub(r"[^A-Za-z0-9_]", "_", slug_clean)[:32]}'
            self.temp_actors[key] = TempActorSheet(
                id=tid,
                slug=slug_clean,
                name=slug_clean,
                display_name=slug_clean if subtype == 'character' else '',
                actor_subtype=subtype,
                frame_width=fw,
                frame_height=fh,
                is_breather=breather,
                vanilla_texture=True,
            )
        return self.temp_actors[key]

    def _ensure_cutscene_map(self, map_name: str) -> None:
        if map_name not in self.cutscene_maps:
            safe_slug = re.sub(r'[^A-Za-z0-9_]', '_', map_name)[:64] or 'temp_map'
            self.cutscene_maps[map_name] = CutsceneMap(
                id=map_name,
                slug=safe_slug,
                name=map_name,
                source_kind='tmx_import',
                is_outdoors=True,
                placeholder=False,
                vanilla_map=True,
            )

    def _parse_single_command(
        self,
        raw: str,
        toks: list[str],
        positions: dict[str, tuple[int, int]],
        *,
        in_quick_question: bool = False,
    ) -> tuple[str, Any]:
        """Parse one Stardew command into ('cue'|'anchor'|'end'|'noop'|'map_cut'|'branch'|'raw', payload)."""
        self.stats.total_commands += 1
        cmd = toks[0]
        args = toks[1:]

        if cmd == 'skippable':
            self.skippable = True
            self.stats.native_commands += 1
            return ('noop', None)
        if cmd in _COMPILER_MANAGED_NOOPS:
            self.stats.compiler_managed_commands += 1
            return ('noop', None)
        if cmd == 'move' and len(args) == 1 and args[0].lower() == 'false':
            self.stats.compiler_managed_commands += 1
            return ('anchor', WaitMotionAnchor(mode='all'))

        if cmd in _CSHARP_ONEOFF_COMMANDS:
            self.stats.csharp_oneoff_commands += 1
            return ('raw', RawCommand(id=self._next_id('raw'), blocking=True, commands=(raw,), note=f'Vanilla C# one-off: {cmd}', csharp_oneoff=True))
        if cmd == 'cutscene':
            sub = args[0] if args else ''
            if sub == 'clearTempSprites':
                self.stats.native_commands += 1
                return ('cue', PropAction(id=self._next_id('prop'), mode='remove_prop', clear_all=True))
            self.stats.csharp_oneoff_commands += 1
            return ('raw', RawCommand(id=self._next_id('raw'), blocking=True, commands=(raw,), note=f'Vanilla C# cutscene: {sub}', csharp_oneoff=True))
        if cmd == 'specificTemporarySprite':
            sub = args[0] if args else ''
            if sub == 'heart' and len(args) >= 3:
                self.stats.native_commands += 1
                return ('cue', PropAction(id=self._next_id('fx'), mode='fx_preset', preset='floating_heart', x=_to_float(args[1]), y=_to_float(args[2])))
            if sub == 'swordswipe' and len(args) >= 3:
                self.stats.native_commands += 1
                return ('cue', PropAction(id=self._next_id('fx'), mode='fx_preset', preset='sword_swipe', x=_to_float(args[1]), y=_to_float(args[2])))
            if sub == 'removeSprite' and len(args) >= 2:
                self.stats.native_commands += 1
                return ('cue', PropAction(id=self._next_id('prop'), mode='remove_prop', instance_id=args[1]))
            self.stats.csharp_oneoff_commands += 1
            return ('raw', RawCommand(id=self._next_id('raw'), blocking=False, commands=(raw,), note=f'Vanilla C# specificTemporarySprite: {sub}', csharp_oneoff=True))
        if cmd == 'question' and args and args[0] in _CSHARP_ONEOFF_QUESTIONS:
            self.stats.csharp_oneoff_commands += 1
            return ('raw', RawCommand(id=self._next_id('raw'), blocking=True, commands=(raw,), note=f'Vanilla C# question: {args[0]}', csharp_oneoff=True))
        if cmd == 'end' and args and args[0] == 'Maru1':
            self.stats.csharp_oneoff_commands += 1
            return ('raw', RawCommand(id=self._next_id('raw'), blocking=True, commands=(raw,), note='Vanilla C# end Maru1', csharp_oneoff=True))

        if cmd == 'changeToTemporaryMap' and args:
            self.stats.native_commands += 1
            self._ensure_cutscene_map(args[0])
            return ('map_cut', ('cutscene_map', args[0]))
        if cmd == 'changeLocation' and args:
            self.stats.native_commands += 1
            return ('map_cut', ('vanilla', args[0]))

        if cmd == 'speak' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('anchor', DialogueAnchor(style='speak', actor=args[0], text=args[1]))
        if cmd == 'message' and args:
            self.stats.native_commands += 1
            return ('anchor', DialogueAnchor(style='message', actor='farmer', text=args[0]))
        if cmd == 'splitSpeak' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('anchor', DialogueAnchor(style='split_speak', actor=args[0], split_texts=tuple(args[1].split('~'))))
        if cmd == 'textAboveHead' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('cue', ActorFx(id=self._next_id('fx'), effect='text_above_head', actor=args[0], text=args[1]))

        if cmd == 'pause' and args:
            self.stats.native_commands += 1
            return ('anchor', PauseAnchor(duration_ms=max(1, _to_int(args[0], 500))))
        if cmd == 'waitForAllStationary':
            self.stats.native_commands += 1
            return ('anchor', WaitMotionAnchor(mode='all'))
        if cmd == 'proceedPosition' and args:
            self.stats.native_commands += 1
            target_tile = (_to_int(args[1]), _to_int(args[2])) if len(args) >= 3 else None
            return ('anchor', WaitMotionAnchor(mode='actor', actor=args[0], target_tile=target_tile))

        if cmd == 'faceDirection' and len(args) >= 2:
            self.stats.native_commands += 1
            cont = len(args) >= 3 and args[2].lower() == 'true'
            return ('cue', ActorMotion(id=self._next_id('mot'), mode='face', actor=args[0], facing=_to_int(args[1], 2), continue_immediately=cont))
        if cmd == 'warp' and len(args) >= 3:
            self.stats.native_commands += 1
            wx, wy = _to_int(args[1]), _to_int(args[2])
            positions[args[0]] = (wx, wy)
            return ('cue', ActorMotion(id=self._next_id('mot'), mode='warp', actor=args[0], x=wx, y=wy, offstage=(wx <= -100 and wy <= -100)))
        if cmd == 'positionOffset' and len(args) >= 3:
            self.stats.native_commands += 1
            return ('cue', ActorMotion(id=self._next_id('mot'), mode='position_offset', actor=args[0], dx_px=_to_int(args[1]), dy_px=_to_int(args[2]), smooth_steps=1))
        if cmd == 'drawOffset' and len(args) >= 3:
            self.stats.native_commands += 1
            return ('cue', ActorMotion(id=self._next_id('mot'), mode='draw_offset', actor=args[0], dx_px=_to_int(args[1]), dy_px=_to_int(args[2])))
        if cmd == 'speed' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('cue', ActorMotion(id=self._next_id('mot'), mode='set_speed', actor=args[0], speed=_to_int(args[1], 2)))
        if cmd == 'stopAdvancedMoves':
            self.stats.native_commands += 1
            wait_next = bool(args and args[0].lower() == 'next')
            return ('cue', ActorMotion(id=self._next_id('mot'), mode='stop_patrols', wait_next_tile=wait_next))
        if cmd == 'move' and len(args) >= 4:
            self.stats.native_commands += 1
            actor = args[0]
            dx, dy, facing = _to_int(args[1]), _to_int(args[2]), _to_int(args[3], 2)
            cur_x, cur_y = positions.get(actor, (0, 0))
            nx, ny = cur_x + dx, cur_y + dy
            positions[actor] = (nx, ny)
            blocking = not (len(args) >= 5 and args[4].lower() == 'true')
            walk = WalkAction(
                id=self._next_id('walk'),
                blocking=blocking,
                actor=actor,
                waypoints=(Waypoint(x=nx, y=ny, facing=facing),),
                final_facing=facing,
            )
            return ('anchor' if blocking else 'cue', walk)
        if cmd == 'advancedMove' and len(args) >= 2:
            self.stats.native_commands += 1
            actor = args[0]
            loop = args[1].lower() == 'true'
            cur_x, cur_y = positions.get(actor, (0, 0))
            waypoints: list[Waypoint] = []
            final_facing: int | None = None
            pair_args = args[2:]
            for idx in range(0, len(pair_args) - 1, 2):
                a, b = _to_int(pair_args[idx]), _to_int(pair_args[idx + 1])
                if a != 0 and b != 0:
                    face_dir = _INV_ADV_DIR.get(a, 2)
                    waypoints.append(Waypoint(x=cur_x, y=cur_y, pause_ms=b, facing=face_dir))
                    final_facing = face_dir
                elif a == 0 and b != 0:
                    cur_y += b
                    waypoints.append(Waypoint(x=cur_x, y=cur_y))
                elif b == 0 and a != 0:
                    cur_x += a
                    waypoints.append(Waypoint(x=cur_x, y=cur_y))
            positions[actor] = (cur_x, cur_y)
            return ('cue', WalkAction(
                id=self._next_id('walk'),
                blocking=False,
                actor=actor,
                waypoints=tuple(waypoints),
                final_facing=final_facing,
                loop=loop,
            ))

        if cmd == 'showFrame' and args:
            self.stats.native_commands += 1
            if len(args) == 1:
                return ('cue', SpriteAction(id=self._next_id('spr'), mode='pose', actor='farmer', frame=_to_int(args[0])))
            actor = args[0]
            frame = _to_int(args[1])
            flip = len(args) >= 3 and args[2].lower() == 'true'
            return ('cue', SpriteAction(id=self._next_id('spr'), mode='pose', actor=actor, frame=frame, flip=flip))
        if cmd == 'showKissFrame' and args:
            self.stats.native_commands += 1
            flip = len(args) >= 2 and args[1].lower() == 'true'
            return ('cue', SpriteAction(id=self._next_id('spr'), mode='kiss_frame', actor=args[0], flip=flip))
        if cmd == 'animate' and len(args) >= 5:
            self.stats.native_commands += 1
            actor = args[0]
            flip = args[1].lower() == 'true'
            loop = args[2].lower() == 'true'
            frame_ms = max(16, _to_int(args[3], 180))
            frames = [_to_int(f) for f in args[4:]]
            steps = _compress_frame_steps(frames)
            return ('cue', SpriteAction(
                id=self._next_id('spr'),
                mode='animate',
                actor=actor,
                inline_steps=steps,
                frame_ms=frame_ms,
                anim_mode='loop' if loop else 'once',
                flip=flip,
            ))
        if cmd == 'stopAnimation' and args:
            self.stats.native_commands += 1
            end_frame = _to_int(args[1], -1) if len(args) >= 2 else -1
            return ('cue', SpriteAction(id=self._next_id('spr'), mode='stop', actor=args[0], end_frame=end_frame))
        if cmd == 'changeSprite' and args:
            self.stats.native_commands += 1
            suffix = args[1] if len(args) >= 2 else ''
            return ('cue', OutfitAction(id=self._next_id('out'), actor=args[0], raw_suffix=suffix, apply_sprite=True, apply_portrait=False))
        if cmd == 'changePortrait' and args:
            self.stats.native_commands += 1
            suffix = args[1] if len(args) >= 2 else ''
            return ('cue', OutfitAction(id=self._next_id('out'), actor=args[0], raw_suffix=suffix, apply_sprite=False, apply_portrait=True))

        if cmd == 'emote' and len(args) >= 2:
            self.stats.native_commands += 1
            no_sound = len(args) >= 3 and args[2].lower() == 'true'
            return ('cue', ActorFx(id=self._next_id('fx'), effect='emote', actor=args[0], emote_id=_to_int(args[1], 20), no_sound=no_sound))
        if cmd == 'jump' and args:
            self.stats.native_commands += 1
            vel = _to_float(args[1], 8.0) if len(args) >= 2 else 8.0
            return ('cue', ActorFx(id=self._next_id('fx'), effect='jump', actor=args[0], velocity=vel))
        if cmd == 'shake' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('cue', ActorFx(id=self._next_id('fx'), effect='shake', actor=args[0], duration_ms=_to_int(args[1], 1000)))
        if cmd == 'startJittering':
            self.stats.native_commands += 1
            return ('cue', ActorFx(id=self._next_id('fx'), effect='jitter_start', actor='farmer'))
        if cmd == 'stopJittering':
            self.stats.native_commands += 1
            return ('cue', ActorFx(id=self._next_id('fx'), effect='jitter_stop', actor='farmer'))
        if cmd == 'eyes' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('cue', ActorFx(id=self._next_id('fx'), effect='eyes', actor='farmer', eye_state=_to_int(args[0], 1), blink_timer_ms=_to_int(args[1], -2000)))
        if cmd == 'farmerEat' and args:
            self.stats.native_commands += 1
            return ('cue', ActorFx(id=self._next_id('fx'), effect='farmer_eat', actor='farmer', item_id=args[0]))
        if cmd == 'swimming' and args:
            self.stats.native_commands += 1
            return ('cue', ActorFx(id=self._next_id('fx'), effect='swim_start', actor=args[0]))
        if cmd == 'stopSwimming' and args:
            self.stats.native_commands += 1
            return ('cue', ActorFx(id=self._next_id('fx'), effect='swim_stop', actor=args[0]))
        if cmd == 'hideShadow' and len(args) >= 2:
            self.stats.native_commands += 1
            eff = 'hide_shadow' if args[1].lower() == 'true' else 'show_shadow'
            return ('cue', ActorFx(id=self._next_id('fx'), effect=eff, actor=args[0]))

        if cmd == 'viewport':
            self.stats.native_commands += 1
            if 'unfreeze' in args:
                return ('cue', CameraAction(id=self._next_id('cam'), mode='follow_farmer'))
            if args and args[0] == 'move' and len(args) >= 4:
                return ('cue', CameraAction(id=self._next_id('cam'), mode='pan_to_tile', pan_velocity=(_to_int(args[1]), _to_int(args[2])), duration_ms=_to_int(args[3], 3000)))
            if len(args) >= 2:
                return ('cue', CameraAction(id=self._next_id('cam'), mode='snap_tile', x=_to_float(args[0]), y=_to_float(args[1]), clamp=('clamp' in args[2:])))
        if cmd == 'globalFade':
            self.stats.native_commands += 1
            spd = _to_float(args[0], 0.007) if args and not args[0].lower() in ('true', 'false') else 0.007
            is_async = any(a.lower() == 'true' for a in args)
            if is_async:
                return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='fade_out_async', speed=spd))
            return ('anchor', FadeAnchor(direction='to_black', speed=spd, use_global_fade=True))
        if cmd == 'globalFadeToClear':
            self.stats.native_commands += 1
            spd = _to_float(args[0], 0.007) if args and not args[0].lower() in ('true', 'false') else 0.007
            is_async = any(a.lower() == 'true' for a in args)
            if is_async:
                return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='fade_in_async', speed=spd))
            return ('anchor', FadeAnchor(direction='to_clear', speed=spd, use_global_fade=True))
        if cmd == 'fade':
            self.stats.native_commands += 1
            if args and args[0].lower() == 'unfade':
                return ('anchor', FadeAnchor(direction='to_clear', use_fade_unfade=True, use_global_fade=False))
            return ('anchor', FadeAnchor(direction='to_black', use_global_fade=False))

        if cmd == 'ambientLight' and len(args) >= 3:
            self.stats.native_commands += 1
            r, g, b = _to_int(args[0]), _to_int(args[1]), _to_int(args[2])
            lmode = 'unlit_bright' if (r, g, b) == (0, 0, 0) else 'custom'
            return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='ambient', lighting_mode=lmode, ambient_rgb=(r, g, b)))
        if cmd == 'glow' and len(args) >= 3:
            self.stats.native_commands += 1
            r, g, b = max(0, min(255, _to_int(args[0]))), max(0, min(255, _to_int(args[1]))), max(0, min(255, _to_int(args[2])))
            hold = len(args) >= 4 and args[3].lower() == 'true'
            return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='glow', tint_hex=f'#{r:02X}{g:02X}{b:02X}', hold=hold))
        if cmd == 'stopGlowing':
            self.stats.native_commands += 1
            return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='stop_glow'))
        if cmd == 'bgColor' and len(args) >= 3:
            self.stats.native_commands += 1
            r, g, b = max(0, min(255, _to_int(args[0]))), max(0, min(255, _to_int(args[1]))), max(0, min(255, _to_int(args[2])))
            return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='bg_color', tint_hex=f'#{r:02X}{g:02X}{b:02X}'))
        if cmd == 'playMusic' and args:
            self.stats.native_commands += 1
            return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='play_music', track_or_cue=args[0]))
        if cmd == 'stopMusic':
            self.stats.native_commands += 1
            return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='stop_music'))
        if cmd == 'playSound' and args:
            self.stats.native_commands += 1
            return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='play_sound', track_or_cue=args[0]))
        if cmd == 'stopSound' and args:
            self.stats.native_commands += 1
            return ('cue', MoodAudioAction(id=self._next_id('aud'), mode='stop_sound', track_or_cue=args[0]))
        if cmd == 'screenFlash' and args:
            self.stats.native_commands += 1
            return ('cue', PropAction(id=self._next_id('fx'), mode='fx_preset', preset='screen_flash', intensity=_to_float(args[0], 1.0)))

        if cmd == 'temporarySprite' and len(args) >= 5:
            self.stats.native_commands += 1
            x, y = _to_float(args[0]), _to_float(args[1])
            row, frames, fms = _to_int(args[2], 10), _to_int(args[3], 8), _to_int(args[4], 50)
            flip = len(args) >= 6 and args[5].lower() == 'true'
            preset: PropPresetKind = 'electric_sparks' if row == 27 else 'explosion_puff' if row == 4 else 'sparkles'
            return ('cue', PropAction(
                id=self._next_id('fx'),
                mode='fx_preset',
                preset=preset,
                x=x, y=y, flip=flip, preset_row=row, preset_frames=frames, preset_frame_ms=fms,
            ))
        if cmd == 'removeSprite' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('cue', PropAction(id=self._next_id('prop'), mode='remove_prop', x=_to_float(args[0]), y=_to_float(args[1])))
        if cmd == 'removeTemporarySprites':
            self.stats.native_commands += 1
            return ('cue', PropAction(id=self._next_id('prop'), mode='remove_prop', clear_all=True))
        if cmd == 'addLantern' and len(args) >= 4:
            self.stats.native_commands += 1
            return ('cue', PropAction(id=self._next_id('fx'), mode='fx_preset', preset='lantern_glow', x=_to_float(args[1]), y=_to_float(args[2]), light_radius=_to_int(args[3], 1)))
        if cmd == 'addObject' and len(args) >= 3:
            self.stats.native_commands += 1
            return ('cue', PropAction(id=self._next_id('prop'), mode='spawn_item', item_id=args[2], x=_to_float(args[0]), y=_to_float(args[1])))
        if cmd == 'addBigProp' and len(args) >= 3:
            self.stats.native_commands += 1
            return ('cue', PropAction(id=self._next_id('prop'), mode='spawn_item', big_craftable_id=args[2], x=_to_float(args[0]), y=_to_float(args[1])))
        if cmd == 'addTemporaryActor' and len(args) >= 6:
            self.stats.native_commands += 1
            tex = args[0]
            fw, fh = _to_int(args[1], 16), _to_int(args[2], 32)
            ax, ay, facing = _to_int(args[3]), _to_int(args[4]), _to_int(args[5], 2)
            breather = len(args) >= 7 and args[6].lower() == 'true'
            subtype_raw = args[7] if len(args) >= 8 else 'character'
            alias = args[8] if len(args) >= 9 else tex
            sheet = self._ensure_temp_actor(tex, fw, fh, breather, subtype_raw)
            positions[alias] = (ax, ay)
            return ('cue', PropAction(id=self._next_id('ta'), mode='spawn_temp_actor', temp_actor_id=sheet.id, instance_name=alias, x=float(ax), y=float(ay), facing=facing))
        if cmd == 'makeInvisible' and len(args) >= 2:
            self.stats.native_commands += 1
            w = _to_int(args[2], 1) if len(args) >= 4 else 1
            h = _to_int(args[3], 1) if len(args) >= 4 else 1
            return ('cue', TileAction(id=self._next_id('tile'), mode='make_invisible', x=_to_int(args[0]), y=_to_int(args[1]), width=w, height=h))
        if cmd == 'doAction' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('cue', TileAction(id=self._next_id('tile'), mode='do_action', x=_to_int(args[0]), y=_to_int(args[1])))
        if cmd == 'changeMapTile' and len(args) >= 4:
            self.stats.native_commands += 1
            layer: TileLayerName = cast(TileLayerName, args[0]) if args[0] in ('Back', 'Buildings', 'Front', 'AlwaysFront') else 'Buildings'
            return ('cue', TileAction(id=self._next_id('tile'), mode='change_tile', layer=layer, x=_to_int(args[1]), y=_to_int(args[2]), tile_index=_to_int(args[3])))
        if cmd == 'removeTile' and len(args) >= 3:
            self.stats.native_commands += 1
            layer = cast(TileLayerName, args[2]) if args[2] in ('Back', 'Buildings', 'Front', 'AlwaysFront') else 'Buildings'
            return ('cue', TileAction(id=self._next_id('tile'), mode='remove_tile', layer=layer, x=_to_int(args[0]), y=_to_int(args[1])))

        if cmd == 'friendship' and len(args) >= 2:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='friendship', actor=args[0], amount=_to_int(args[1])))
        if cmd == 'addMailReceived' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='set_flag', target_id=args[0]))
        if cmd == 'mail' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='mail_tomorrow', target_id=args[0]))
        if cmd == 'addConversationTopic' and args:
            self.stats.native_commands += 1
            days = _to_int(args[1], 4) if len(args) >= 2 else 4
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='conversation_topic', target_id=args[0], days=days))
        if cmd == 'addWorldState' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='add_world_state', target_id=args[0]))
        if cmd == 'removeWorldState' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='remove_world_state', target_id=args[0]))
        if cmd == 'money' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='money', amount=_to_int(args[0])))
        if cmd == 'addQuest' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='add_quest', target_id=args[0]))
        if cmd == 'removeQuest' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='remove_quest', target_id=args[0]))
        if cmd == 'itemAboveHead' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='item_above_head', target_id=args[0]))
        if cmd == 'removeItem' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='remove_item', target_id=args[0]))
        if cmd == 'addCookingRecipe' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='add_cooking_recipe', target_id=' '.join(args)))
        if cmd == 'addCraftingRecipe' and args:
            self.stats.native_commands += 1
            return ('cue', StoryEffect(id=self._next_id('eff'), mode='add_crafting_recipe', target_id=' '.join(args)))

        if cmd == 'question' and len(args) >= 2 and args[0] == 'null':
            self.stats.native_commands += 1
            q_parts = args[1].split('#')
            prompt = q_parts[0]
            split_opts = tuple(q_parts[1:])
            return ('anchor', ChoiceAnchor(mode='set_split', prompt=prompt, question_key='null', split_options=split_opts))
        if cmd == 'quickQuestion':
            self.stats.native_commands += 1
            raw_segs = raw.split('(break)')
            header_text = raw_segs[0][len('quickQuestion'):].strip()
            if header_text.startswith('"') and header_text.endswith('"') and len(header_text) >= 2:
                header_text = header_text[1:-1]
            h_parts = header_text.split('#')
            prompt = h_parts[0]
            labels = h_parts[1:]
            q_opts: list[QuickReplyOption] = []
            for idx, body in enumerate(raw_segs[1:]):
                label = labels[idx] if idx < len(labels) else f'Option {idx + 1}'
                opt_beats: list[Beat] = []
                pending_cues: list[Any] = []
                sub_pos = dict(positions)
                for sub_raw in _v2_split_delimited(body, '\\'):
                    sub_s = sub_raw.strip()
                    if not sub_s:
                        continue
                    sub_toks = _v2_tokenize(sub_s)
                    if not sub_toks:
                        continue
                    skind, spayload = self._parse_single_command(sub_s, sub_toks, sub_pos, in_quick_question=True)
                    if skind == 'cue' and spayload is not None:
                        pending_cues.append(spayload)
                    elif skind == 'anchor' and spayload is not None:
                        opt_beats.append(Beat(id=self._next_id('qqb'), cues=tuple(pending_cues), anchor=spayload))
                        pending_cues = []
                    elif skind == 'raw' and spayload is not None:
                        opt_beats.append(Beat(id=self._next_id('qqb'), cues=tuple(pending_cues), anchor=spayload))
                        pending_cues = []
                if pending_cues:
                    opt_beats.append(Beat(id=self._next_id('qqb'), cues=tuple(pending_cues)))
                q_opts.append(QuickReplyOption(id=self._next_id('qqo'), label=label, beats=tuple(opt_beats)))
            return ('anchor', ChoiceAnchor(mode='quick_reply', prompt=prompt, quick_options=tuple(q_opts)))

        if cmd == 'end':
            self.stats.native_commands += 1
            if not args:
                return ('end', EndBehavior(kind='standard'))
            sub = args[0]
            if sub == 'dialogue' and len(args) >= 3:
                return ('end', EndBehavior(kind='dialogue', actor=args[1], dialogue=args[2]))
            if sub == 'dialogueWarpOut' and len(args) >= 3:
                return ('end', EndBehavior(kind='dialogue_warp_out', actor=args[1], dialogue=args[2]))
            if sub == 'warpOut':
                return ('end', EndBehavior(kind='warp_out'))
            if sub == 'position' and len(args) >= 3:
                return ('end', EndBehavior(kind='position', x=_to_int(args[1]), y=_to_int(args[2])))
            if sub == 'invisible' and len(args) >= 2:
                return ('end', EndBehavior(kind='invisible', actor=args[1]))
            if sub == 'invisibleWarpOut' and len(args) >= 2:
                return ('end', EndBehavior(kind='invisible_warp_out', actor=args[1]))
            if sub == 'newDay':
                return ('end', EndBehavior(kind='new_day'))
            if sub == 'bed':
                return ('end', EndBehavior(kind='bed'))
            if sub == 'wedding':
                return ('end', EndBehavior(kind='wedding'))
            return ('end', EndBehavior(kind='standard'))

        self.stats.unexpected_raw_commands += 1
        self.stats.unexpected_raw_list.append(raw)
        return ('raw', RawCommand(id=self._next_id('raw'), blocking=True, commands=(raw,), note=f'Unmapped command: {cmd}', csharp_oneoff=False))

    def _parse_branch_target(self, active_loc: str, target_id: str, parent_positions: dict[str, tuple[int, int]]) -> str | None:
        if not self.include_branches:
            return None
        node = (active_loc, target_id)
        if node in self._branch_id_map:
            return self._branch_id_map[node]
        sub_script = self._find_entry_script(active_loc, target_id)
        if sub_script is None:
            return None
        bid = f'{active_loc}_{target_id}'
        if bid in self.branches:
            bid = f'{bid}_{self._next_id("br")}'
        self._branch_id_map[node] = bid
        if node in self._parsing_stack:
            return bid
        self._parsing_stack.add(node)
        try:
            self.stats.entries_parsed += 1
            segs, end_b = self._parse_command_stream(
                _v2_split_delimited(sub_script, '/'),
                active_loc=active_loc,
                positions=dict(parent_positions),
            )
            self.branches[bid] = ChoiceBranch(
                id=bid,
                name=target_id,
                segments=tuple(segs),
                rejoin=False,
                end_behavior=end_b,
            )
            self.stats.branch_count += 1
        finally:
            self._parsing_stack.discard(node)
        return bid

    def _parse_command_stream(
        self,
        raw_parts: list[str],
        *,
        active_loc: str,
        positions: dict[str, tuple[int, int]],
    ) -> tuple[list[Beat | SceneCut], EndBehavior]:
        segments: list[Beat | SceneCut] = []
        pending_cues: list[Any] = []
        end_behavior = EndBehavior(kind='standard')
        cur_loc = active_loc

        def flush_cues() -> None:
            nonlocal pending_cues
            if pending_cues:
                segments.append(Beat(id=self._next_id('beat'), cues=tuple(pending_cues)))
                pending_cues = []

        idx = 0
        n = len(raw_parts)
        while idx < n:
            raw = raw_parts[idx].strip()
            idx += 1
            if not raw:
                continue
            toks = _v2_tokenize(raw)
            if not toks:
                continue
            cmd = toks[0]
            args = toks[1:]

            # Handle C#-hardcoded branch dispatchers (still record command as csharp_oneoff, AND parse sub-entries!)
            if len(toks) >= 2 and (cmd, args[0]) in _DISPATCH:
                dloc, dtargets = _DISPATCH[(cmd, args[0])]
                kind, payload = self._parse_single_command(raw, toks, positions)
                segments.append(Beat(id=self._next_id('beat'), cues=tuple(pending_cues), anchor=payload))
                pending_cues = []
                for dt in dtargets:
                    self._parse_branch_target(dloc, dt, positions)
                continue

            # Handle `question fork0|fork1|fork2` paired with upcoming `fork <target>`
            if cmd == 'question' and len(args) >= 2 and args[0].startswith('fork'):
                self.stats.total_commands += 1
                self.stats.native_commands += 1
                q_key = args[0]
                q_parts = args[1].split('#')
                prompt = q_parts[0]
                labels = q_parts[1:]

                # Look ahead up to 3 commands for the matching `fork <target>`
                fork_idx = None
                for look in range(idx, min(n, idx + 4)):
                    ltoks = _v2_tokenize(raw_parts[look].strip())
                    if ltoks and ltoks[0] == 'fork' and len(ltoks) == 2:
                        fork_idx = look
                        break

                if fork_idx is not None:
                    fork_toks = _v2_tokenize(raw_parts[fork_idx].strip())
                    target_key = fork_toks[1]
                    if self.include_branches and self._find_entry_script(cur_loc, target_key) is not None:
                        # Emit any intervening cues (e.g. Alex 10h `pause 500`) right before choice
                        for mid in range(idx, fork_idx):
                            mraw = raw_parts[mid].strip()
                            if not mraw:
                                continue
                            mtoks = _v2_tokenize(mraw)
                            if not mtoks:
                                continue
                            mk, mp = self._parse_single_command(mraw, mtoks, positions)
                            if mk == 'cue' and mp is not None:
                                pending_cues.append(mp)
                            elif mk in ('anchor', 'raw') and mp is not None:
                                segments.append(Beat(id=self._next_id('beat'), cues=tuple(pending_cues), anchor=mp))
                                pending_cues = []

                        self.stats.total_commands += 1
                        self.stats.native_commands += 1
                        forked_bid = self._parse_branch_target(cur_loc, target_key, positions)

                        # Remaining tail is the fall-through option
                        tail_parts = raw_parts[fork_idx + 1:]
                        if forked_bid is not None:
                            fall_bid = f'fall_{self._next_id("br")}'
                            fall_segs, fall_end = self._parse_command_stream(
                                tail_parts, active_loc=cur_loc, positions=dict(positions)
                            )
                            self.branches[fall_bid] = ChoiceBranch(
                                id=fall_bid,
                                name=labels[0] if q_key != 'fork0' and labels else (labels[1] if len(labels) > 1 else 'Continue'),
                                segments=tuple(fall_segs),
                                rejoin=False,
                                end_behavior=fall_end,
                            )
                            self.stats.branch_count += 1
                            fork_opt_idx = _to_int(q_key[4:], 0)
                            branch_opts: list[BranchOption] = []
                            for o_i, lbl in enumerate(labels or ['Option 1', 'Option 2']):
                                target_bid = forked_bid if o_i == fork_opt_idx else fall_bid
                                branch_opts.append(BranchOption(id=self._next_id('opt'), label=lbl, branch_id=target_bid))
                            segments.append(
                                Beat(
                                    id=self._next_id('beat'),
                                    cues=tuple(pending_cues),
                                    anchor=ChoiceAnchor(
                                        mode='branch',
                                        prompt=prompt,
                                        question_key=q_key,
                                        branch_options=tuple(branch_opts),
                                    ),
                                )
                            )
                            pending_cues = []
                            return segments, end_behavior

                # Fallback if target branch wasn't provided in events_by_loc
                q_opts = tuple(QuickReplyOption(id=self._next_id('qqo'), label=lbl) for lbl in (labels or ['Yes', 'No']))
                segments.append(Beat(id=self._next_id('beat'), cues=tuple(pending_cues), anchor=ChoiceAnchor(mode='quick_reply', prompt=prompt, quick_options=q_opts)))
                pending_cues = []
                continue

            # Standalone `fork <target>` or `fork <cond> <target>`
            if cmd == 'fork' and len(args) in (1, 2):
                self.stats.total_commands += 1
                self.stats.native_commands += 1
                cond = args[0] if len(args) == 2 else ''
                target_key = args[-1]
                true_bid = self._parse_branch_target(cur_loc, target_key, positions)
                if true_bid is not None:
                    segments.append(
                        Beat(
                            id=self._next_id('beat'),
                            cues=tuple(pending_cues),
                            anchor=ChoiceAnchor(
                                mode='conditional_branch',
                                condition_flag_or_answer=cond,
                                if_true_branch_id=true_bid,
                                if_false_branch_id=None,
                            ),
                        )
                    )
                    pending_cues = []
                continue

            # `switchEvent <target>` -> inline linear continuation (avoids artificial nesting depth)
            if cmd == 'switchEvent' and len(args) >= 1:
                self.stats.total_commands += 1
                self.stats.native_commands += 1
                target_key = args[0]
                node = (cur_loc, target_key)
                sub_script = self._find_entry_script(cur_loc, target_key) if self.include_branches else None
                if sub_script is not None and node not in self._parsing_stack:
                    self._parsing_stack.add(node)
                    try:
                        self.stats.entries_parsed += 1
                        flush_cues()
                        sub_segs, sub_end = self._parse_command_stream(
                            _v2_split_delimited(sub_script, '/'),
                            active_loc=cur_loc,
                            positions=positions,
                        )
                        segments.extend(sub_segs)
                        end_behavior = sub_end
                    finally:
                        self._parsing_stack.discard(node)
                    return segments, end_behavior
                continue

            # Normal single command
            kind, payload = self._parse_single_command(raw, toks, positions)
            if kind == 'noop':
                continue
            if kind == 'cue' and payload is not None:
                pending_cues.append(payload)
            elif kind == 'anchor' and payload is not None:
                segments.append(Beat(id=self._next_id('beat'), cues=tuple(pending_cues), anchor=payload))
                pending_cues = []
            elif kind == 'raw' and payload is not None:
                if payload.blocking:
                    segments.append(Beat(id=self._next_id('beat'), cues=tuple(pending_cues), anchor=payload))
                    pending_cues = []
                else:
                    pending_cues.append(payload)
            elif kind == 'map_cut':
                flush_cues()
                map_kind, target_map = payload
                cur_loc = 'Temp' if map_kind == 'cutscene_map' else target_map
                # Capture the rest of the stream inside this SceneCut's beats or split at next map_cut
                segments.append(
                    SceneCut(
                        id=self._next_id('cut'),
                        name=target_map,
                        map_ref=MapRef(kind=map_kind, target_id=target_map),
                        transition_in=SceneTransition(kind='instant'),
                        music='continue',
                        camera_start=CameraStart(mode='tile', x=-1000, y=-1000, clamp=False),
                        ambient_mood=AmbientMood(lighting_mode='natural'),
                        actors=(),
                        beats=(),
                    )
                )
            elif kind == 'end':
                flush_cues()
                end_behavior = payload
                return segments, end_behavior

        flush_cues()
        return segments, end_behavior

    def parse(self) -> tuple[StoryEvent, EventAssetPack, VanillaParseStats]:
        eid, hearts, trigger = _parse_v2_preconditions(self.event_key, target_npc=self.target_npc)
        parts = _v2_split_delimited(self.script, '/')
        self.stats.entries_parsed += 1

        music = parts[0].strip() if len(parts) > 0 else 'continue'
        cam_toks = _v2_tokenize(parts[1]) if len(parts) > 1 else []
        cast_toks = _v2_tokenize(parts[2]) if len(parts) > 2 else []

        cx = _to_int(cam_toks[0], 0) if len(cam_toks) >= 2 else 0
        cy = _to_int(cam_toks[1], 0) if len(cam_toks) >= 2 else 0

        actors: list[ActorPlacement] = []
        positions: dict[str, tuple[int, int]] = {}
        for idx in range(0, len(cast_toks) - 3, 4):
            aname = cast_toks[idx]
            ax, ay, af = _to_int(cast_toks[idx + 1]), _to_int(cast_toks[idx + 2]), _to_int(cast_toks[idx + 3], 2)
            actors.append(
                ActorPlacement(
                    id=self._next_id('act'),
                    actor_id=aname,
                    x=ax,
                    y=ay,
                    facing=af if 0 <= af <= 3 else 2,
                    offstage=(ax <= -100 and ay <= -100),
                )
            )
            positions[aname] = (ax, ay)

        # Parse primary command stream
        body_parts = parts[3:] if len(parts) >= 3 else parts
        flat_segments, end_behavior = self._parse_command_stream(
            body_parts, active_loc=self.location, positions=positions
        )

        # Group flat_segments into SceneCuts: beats before first SceneCut go into cut0;
        # beats following each SceneCut go into that SceneCut!
        scenes: list[SceneCut] = []
        cut0_beats: list[Beat] = []
        current_cut: SceneCut | None = None
        current_beats: list[Beat] = cut0_beats

        for seg in flat_segments:
            if isinstance(seg, SceneCut):
                if current_cut is None:
                    scenes.append(
                        SceneCut(
                            id=self._next_id('cut'),
                            name=f'Opening · {self.location}',
                            map_ref=MapRef(kind='vanilla', target_id=self.location),
                            transition_in=SceneTransition(kind='stay_black' if (cx <= -100 and cy <= -100) else 'instant'),
                            music=music or 'continue',
                            camera_start=CameraStart(mode='tile', x=cx, y=cy, clamp=False),
                            ambient_mood=AmbientMood(lighting_mode='natural'),
                            actors=tuple(actors),
                            beats=tuple(cut0_beats),
                        )
                    )
                else:
                    scenes.append(
                        SceneCut(
                            id=current_cut.id,
                            name=current_cut.name,
                            map_ref=current_cut.map_ref,
                            transition_in=current_cut.transition_in,
                            music=current_cut.music,
                            camera_start=current_cut.camera_start,
                            ambient_mood=current_cut.ambient_mood,
                            actors=current_cut.actors,
                            beats=tuple(current_beats),
                        )
                    )
                current_cut = seg
                current_beats = list(seg.beats)
            else:
                current_beats.append(seg)

        if current_cut is None:
            scenes.append(
                SceneCut(
                    id=self._next_id('cut'),
                    name=f'Opening · {self.location}',
                    map_ref=MapRef(kind='vanilla', target_id=self.location),
                    transition_in=SceneTransition(kind='stay_black' if (cx <= -100 and cy <= -100) else 'instant'),
                    music=music or 'continue',
                    camera_start=CameraStart(mode='tile', x=cx, y=cy, clamp=False),
                    ambient_mood=AmbientMood(lighting_mode='natural'),
                    actors=tuple(actors),
                    beats=tuple(cut0_beats),
                )
            )
        else:
            scenes.append(
                SceneCut(
                    id=current_cut.id,
                    name=current_cut.name,
                    map_ref=current_cut.map_ref,
                    transition_in=current_cut.transition_in,
                    music=current_cut.music,
                    camera_start=current_cut.camera_start,
                    ambient_mood=current_cut.ambient_mood,
                    actors=current_cut.actors,
                    beats=tuple(current_beats),
                )
            )

        category: EventCategory = (
            'marriage' if trigger.relationship == 'married'
            else 'romance' if trigger.relationship == 'dating'
            else 'heart'
        )
        story_event = StoryEvent(
            id=f'vanilla_{self.location}_{eid}',
            schema_version=2,
            name=f'{self.target_npc or self.location} · {eid}',
            game_event_slug=f'vanilla_{re.sub(r"[^A-Za-z0-9_]", "_", eid)}',
            category=category,
            hearts=hearts,
            status='draft',
            trigger_location=self.location,
            trigger=trigger,
            scenes=tuple(scenes),
            branches=self.branches,
            end_behavior=end_behavior,
            aftermath=EventAftermath(),
            skippable=self.skippable,
            notes=StoryNotes(description=f'Parsed from Stardew Valley Data/Events/{self.location} ({eid}).'),
            vanilla_source={
                'game': 'Stardew Valley',
                'location': self.location,
                'event_id': eid,
                'event_key': self.event_key,
            },
        )
        assets = EventAssetPack(
            temp_actors=tuple(self.temp_actors.values()),
            cutscene_maps=tuple(self.cutscene_maps.values()),
        )
        return story_event, assets, self.stats


def parse_vanilla_event_to_v2(
    location: str,
    event_key: str,
    script: str,
    *,
    events_by_loc: dict[str, dict[str, str]] | None = None,
    target_npc: str | None = None,
    include_branches: bool = True,
    return_stats: bool = False,
):
    """Parse any Stardew Valley 1.6.15 event + transitive fork/switchEvent branches into v2 StoryEvent.

    Returns `(StoryEvent, EventAssetPack)` by default, or `(StoryEvent, EventAssetPack, VanillaParseStats)`
    when `return_stats=True`.
    """
    parser = _VanillaV2Parser(
        location,
        event_key,
        script,
        events_by_loc=events_by_loc,
        target_npc=target_npc,
        include_branches=include_branches,
    )
    event, assets, stats = parser.parse()
    if return_stats:
        return event, assets, stats
    return event, assets


def import_vanilla_event_v2(
    location: str,
    event_key: str,
    script: str,
    *,
    events_by_loc: dict[str, dict[str, str]] | None = None,
    target_npc: str | None = None,
) -> tuple[StoryEvent, EventAssetPack]:
    """Alias matching scripts/verify_canonical_heart_events.py --verify contract."""
    return parse_vanilla_event_to_v2(
        location,
        event_key,
        script,
        events_by_loc=events_by_loc,
        target_npc=target_npc,
        include_branches=True,
        return_stats=False,
    )

