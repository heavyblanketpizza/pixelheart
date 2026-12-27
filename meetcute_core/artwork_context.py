"""Read-only, per-sheet names, preview clips, game roles and project links.

The PNG is authoritative for indices and pixel geometry. Artist manifests
describe the art, never the exported NPC's behavior. Game references opt in
explicitly and do not supply metadata for a similarly named custom NPC.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
import hashlib
import io
import itertools
import json
from pathlib import Path
import re

from PIL import Image

from .artwork_review import ReviewSheet, load_review_sheet
from .dialogue_pages import EMOTIONS, dialogue_pages
from .event_assets import ANIM_MODES, AnimationClip, FrameStep, parse_event_assets
from .gift_reactions import dialogue_lines, reaction_lines
from .projects import APPEARANCE_VARIANTS, project_path
from .story import exported_npc_id


@dataclass(frozen=True)
class ArtworkUse:
    label: str
    target: str
    source: str = "Used in project"
    text: str = ""
    reply: int = 0


@dataclass(frozen=True)
class ArtworkClip:
    """Expanded steps. Repeats and the return leg of ping-pong are explicit."""
    name: str
    frames: tuple[int, ...]
    durations: tuple[int, ...]
    source: str = "Artist preview"
    span: int = 1
    mode: str = "loop"
    flip: bool = False
    phase: str = ""
    action_id: str = ""
    offset: tuple[int, int] = (0, 0)
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class ArtworkContext:
    labels: dict[int, str] = field(default_factory=dict)
    groups: dict[int, str] = field(default_factory=dict)
    clips: tuple[ArtworkClip, ...] = ()
    pairs: dict[int, int] = field(default_factory=dict)
    uses: dict[int, tuple[ArtworkUse, ...]] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    kiss_index: int = 28
    kiss_facing_right: bool = True
    artist_kiss_index: int | None = None
    artist_kiss_facing_right: bool | None = None
    owner: str = "default"
    sprite: bool = False
    blanks: tuple[int, ...] = ()
    manual_groups: tuple[dict, ...] = ()
    reference_actions: tuple = ()
    incomplete_actions: tuple = ()
    action_uses: dict[str, tuple[ArtworkUse, ...]] = field(default_factory=dict)
    legacy_row_hints: dict[int, str] = field(default_factory=dict)

    @cached_property
    def actions(self):
        from .sprite_actions import resolve_actions
        return resolve_actions(self)

    @cached_property
    def by_id(self):
        return {a.id: a for a in self.actions}

    @cached_property
    def action_titles(self):
        """Use the same titles across search, playback, review and filtered views."""
        groups = defaultdict(list)
        for action in self.actions:
            groups[action.name].append(action)
        titles = {}
        for name, group in groups.items():
            unique = len({a.source for a in group}) == len(group)
            for index, action in enumerate(group, start=1):
                detail = action.source if unique and action.source else str(index)
                titles[action.id] = name if len(group) == 1 else f"{name} · {detail}"
        return titles

    @cached_property
    def by_cell(self):
        actions = defaultdict(list)
        for action in self.actions:
            for i in action.cells:
                actions[i].append(action)
        return {i: tuple(groups) for i, groups in actions.items()}

    @cached_property
    def _clip_keys(self):
        """Index the timing data once, even for large expanded event clips."""
        by_frame = defaultdict(list)
        for clip in self.clips:
            data = (clip.name, clip.source, clip.span, clip.mode, clip.flip, clip.frames, clip.durations)
            key = _digest(json.dumps(data, separators=(",", ":")).encode())
            for i in set(clip.frames):
                for offset in range(clip.span):
                    by_frame[i + offset].append(key)
        return by_frame


def _digest(data):
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=6)
def frame_digests(sheet: ReviewSheet) -> tuple[str, ...]:
    """Stable cell identities independent of PNG metadata and compression."""
    with Image.open(io.BytesIO(sheet.png)) as image:
        digests = []
        for index in range(sheet.frame_count):
            x, y, w, h = sheet.frame_rect(index)
            with image.crop((x, y, x+w, y+h)) as part:
                digests.append(_digest(part.tobytes()))
    return tuple(digests)


def artwork_review_key(sheet: ReviewSheet, context: ArtworkContext, index: int) -> str:
    """Keep unrelated reviews valid after a pixel, clip or role change."""
    if type(index) is not int or not 0 <= index < sheet.frame_count:
        raise IndexError("Choose a frame on this sheet.")
    pixels = frame_digests(sheet)
    pair = context.pairs.get(index)
    clips = context._clip_keys.get(index)
    mapping = None
    if sheet.kind == "sprite" and index in (context.kiss_index, context.artist_kiss_index):
        mapping = (context.kiss_index, context.kiss_facing_right,
                   context.artist_kiss_index, context.artist_kiss_facing_right)
    roles = [(u.label, u.target, u.source, u.text, u.reply) for u in context.uses.get(index, ())]
    key = (context.owner, sheet.kind, index, sheet.frame_width, sheet.frame_height, pixels[index],
           context.labels.get(index), context.legacy_row_hints.get(index, context.groups.get(index)), pair,
           pixels[pair:pair+2] if pair is not None else (), mapping, clips, roles)
    return _digest(json.dumps(key, separators=(",", ":")).encode())


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, (list, tuple)) else ()


def _text(value, limit=80):
    if not isinstance(value, str):
        return ""
    return " ".join(re.sub(r"[<>\x00-\x1f\ud800-\udfff]", " ", value[:limit]).split())


def _display(value):
    text = re.sub("[-_]+", " ", _text(value)).strip()
    return text[:1].upper() + text[1:]


def _position(index, count):
    return type(index) is int and 0 <= index < count


def _pair(left, count):
    return _position(left, count - 1) and left % 4 != 3


def _walks(count):
    for row, direction in enumerate(("down", "right", "up", "left")):
        if row * 4 + 4 <= count:
            yield ArtworkClip("Walk " + direction, tuple(range(row*4, row*4+4)), (150,) * 4, "Walk")


def _bounded_read(path, maximum):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
        return None
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    return data if len(data) <= maximum else None


def _manifests(root, kind, owner):
    """Only fixed names under artwork/<kind>s/<look> and one revision level.

    Never open paths supplied by a manifest. An optional sidecar should not
    delay or break the project if it is malformed, too large or unavailable.
    """
    folder = root
    try:
        for part in ("artwork", kind + "s", owner):
            folder = folder / part
            if folder.is_symlink() or not folder.is_dir():
                return
        revisions = sorted(p for p in itertools.islice(folder.iterdir(), 128)
                           if not p.is_symlink() and p.is_dir())[:32]
    except OSError:
        return
    budget = 2 * 1024 * 1024
    for directory in (folder, *revisions):
        for filename in ("frame-manifest.json", "manifest.json"):
            try:
                path = directory / filename
                if not path.resolve().is_relative_to(root):
                    continue
                raw = _bounded_read(path, min(512 * 1024, budget))
                if not raw:
                    continue
                budget -= len(raw)
                data = json.loads(raw)
                if isinstance(data, dict):
                    yield data, directory.name if directory != folder else ""
            except (OSError, RuntimeError, ValueError):
                continue


def _frame_number(frame):
    return frame.get("index", frame.get("Frame"))


def _match(data, sheet, fingerprints):
    """Exact file match or fully verified subset (e.g. an extended sheet)."""
    signature = data.get("extended_png_sha256") or data.get("sheet_sha256") or _dict(data.get("sheet")).get("sha256")
    if isinstance(signature, str) and signature.lower() in fingerprints:
        return 2
    rows = _list(data.get("frames"))
    if not rows or len(rows) > sheet.frame_count:
        return 0
    ids = frame_digests(sheet)
    used = set()
    for row in rows:
        idx = _frame_number(_dict(row))
        if not _position(idx, sheet.frame_count) or idx in used or row.get("rgba_sha256") != ids[idx]:
            return 0
        used.add(idx)
    return 1


def _matching_manifests(sheet, candidates, record, version, *, require_sidecar=False):
    saved = _dict(_dict(_dict(record).get("artwork_context")).get(version))
    if not candidates and not saved:
        return []
    fingerprints = {_digest(sheet.png)}
    if sheet.source_sha256:
        fingerprints.add(sheet.source_sha256)
    result = []
    for data, revision in candidates:
        if match := _match(data, sheet, fingerprints):
            result.append((match, data, revision))
    if require_sidecar and not result:
        return []
    signature = saved.get("sheet_sha256")
    if isinstance(signature, str) and signature in fingerprints:
        result.append((2, saved, ""))
    return result


def _artist_label(row):
    name = row.get("expression") or row.get("Name") or row.get("name") or row.get("label")
    if name:
        return _display(name)
    stem = _text(row.get("filename"), 240).replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    stem = re.sub(r"^(?:frame[-_ ]?)?\d+[-_ ]*", "", stem, flags=re.I)
    stem = re.sub(r"^profile[-_](right|left)", r"\1 profile", stem)
    stem = re.sub(r"[-_]([a-z])$", lambda m: " " + m[1].upper(), stem)
    return _display(stem)


def _artist_group(row):
    text = re.sub(r"^(?:misc|male|female)_|_(?:sequence|composite|art)$", "", _text(row.get("group")))
    return _display(text)


def _artist_clip(name, item, allowed):
    """Preview descriptions can only refer to verified cells of the same row layout."""
    frames = tuple(_list(item.get("frames")))
    times = tuple(_list(item.get("durations")))
    span = item.get("span", 2 if item.get("width") == 32 else 1)
    mode = item.get("mode", "loop")
    if (not frames or len(frames) > 4096 or len(frames) != len(times)
            or type(span) is not int or span not in (1, 2) or mode not in ANIM_MODES
            or not all(type(ms) is int and 1 <= ms <= 60000 for ms in times)
            or not all(type(i) is int and i in allowed and
                       (span == 1 or i % 4 != 3 and i+1 in allowed) for i in frames)):
        return None
    return ArtworkClip(name, frames, times, "Artist preview", span, mode, item.get("flip") is True)


def _artist_data(sheet, manifests, labels, groups, pairs, clips, notes):
    artist_index = artist_facing = None
    sprite = sheet.kind == "sprite"
    for match, data, revision in sorted(manifests, key=lambda m: m[0]):
        rows = _list(data.get("frames"))[:sheet.frame_count]
        allowed = set(range(sheet.frame_count)) if match == 2 else {_frame_number(row) for row in rows}
        for row in map(_dict, rows):
            i = _frame_number(row)
            if not _position(i, sheet.frame_count) or sprite and i < 16:
                continue
            if label := _artist_label(row):
                labels[i] = label
            if group := _artist_group(row):
                groups[i] = group
        if not sprite:
            continue
        fields = _dict(data.get("character_data_fields"))
        index = fields.get("KissSpriteIndex")
        facing = fields.get("KissSpriteFacingRight")
        if _position(index, sheet.frame_count) and index in allowed and isinstance(facing, bool):
            artist_index, artist_facing = index, facing
        for pair in _list(data.get("composite_regions"))[:sheet.frame_count]:
            cells = _list(_dict(pair).get("cells"))
            if (len(cells) == 2 and _pair(cells[0], sheet.frame_count)
                    and type(cells[1]) is int and cells[1] == cells[0] + 1 and set(cells) <= allowed):
                pairs[cells[0]] = pairs[cells[1]] = cells[0]
        animations = dict(itertools.islice(_dict(data.get("preview_animations")).items(), 128))
        if rows and all(isinstance(row, dict) and "Duration" in row for row in rows):
            name = _text(data.get("name") or data.get("animation_name"))
            if not name:
                name = _display(re.split(r"[-_]", revision or _text(data.get("revision")))[0]) or "Sequence"
            animations[name] = {"frames": [_frame_number(r) for r in rows],
                                "durations": [r.get("Duration") for r in rows]}
        for key, item in animations.items():
            item = _dict(item)
            title = _text(item.get("label")) or _display(key) or "Animation"
            title = re.sub(r" art sequence$| pairs \d+.*$", "", title)
            clip = _artist_clip(title, item, allowed)
            if clip is None:
                notes.append("Skipped an invalid artist animation. Check its frame indices and timing.")
                continue
            if any(c.frames == clip.frames and c.durations == clip.durations and
                   c.span == clip.span and c.flip == clip.flip and c.mode == clip.mode for c in clips):
                continue
            if len(clips) >= 132:
                break
            clips.append(clip)
            for i in clip.frames:
                if i >= 16:
                    groups.setdefault(i, clip.name)
    return artist_index, artist_facing


def carry_artwork_context(record: dict, context: ArtworkContext, new_sheet: ReviewSheet, *, version=None) -> None:
    """Attach editor metadata to a newly painted or explicitly forked record.

    Never call this on a replacement upload. The exact pixel digest prevents
    these preview notes leaking to a different version of the same record.
    Project clips and references remain in their respective project files.
    """
    data = {
        # Prefer the actual saved file identity. The sanitized PNG encoding
        # can vary across Pillow versions even when every pixel is the same.
        "sheet_sha256": new_sheet.source_sha256 or _digest(new_sheet.png),
        "frames": [{"index": i, "label": context.labels.get(i, ""), "group": context.groups.get(i, "")}
                   for i in sorted(context.labels.keys() | context.groups.keys()) if i < new_sheet.frame_count],
        "composite_regions": [{"cells": [i, i+1]} for i, left in context.pairs.items() if i == left],
        "preview_animations": {
            str(n): {"label": clip.name, "frames": list(clip.frames), "durations": list(clip.durations),
                     "span": clip.span, "mode": clip.mode, "flip": clip.flip}
            for n, clip in enumerate(context.clips) if clip.source == "Artist preview"
        },
        "character_data_fields": {"KissSpriteIndex": context.artist_kiss_index,
                                  "KissSpriteFacingRight": context.artist_kiss_facing_right},
    }
    key = version or record.get("selected", "original")
    record["artwork_context"] = {**_dict(record.get("artwork_context")), key: data}
    if context.manual_groups:
        record["sprite_groups"] = {**_dict(record.get("sprite_groups")),
                                   key: {"sha256": new_sheet.source_sha256, "groups": list(context.manual_groups)}}


def copy_artist_context(root: Path, variant: str | None, kind: str, record: str | dict,
                        version_paths: dict[str, Path]) -> str | dict:
    """Save As keeps verified preview data, never a sidecar's paths or auxiliary files.

    Read each *copied* version so metadata cannot be bound to a different revision
    if its source changes during Save As. Leave plain file records plain whenever
    no artist metadata applies. Existing editor metadata already travels in JSON.
    """
    candidates = list(_manifests(root, kind, variant or "default"))
    if not candidates:
        return record
    for key, path in version_paths.items():
        try:
            sheet = load_review_sheet(path, kind)
        except (ValueError, OSError):
            # Save As supports unfinished artwork without a reviewable grid.
            continue
        matches = _matching_manifests(sheet, candidates, record, key, require_sidecar=True)
        if not matches:
            continue
        labels, groups, pairs, clips = {}, {}, {}, []
        index, facing = _artist_data(sheet, matches, labels, groups, pairs, clips, [])
        if not (labels or groups or pairs or clips or index is not None):
            continue
        if isinstance(record, str):
            record = {"original": record, "selected": "original"}
        context = ArtworkContext(labels, groups, tuple(clips), pairs, artist_kiss_index=index,
                                 artist_kiss_facing_right=facing)
        carry_artwork_context(record, context, sheet, version=key)
    return record


class _ProjectUses:
    """Index sources once per sheet. Include drafts, but identify them as such."""

    def __init__(self, sheet, character, assets, owner, kiss, facing, clips, notes):
        self.sheet, self.character, self.assets, self.owner = sheet, character, assets, owner
        self.kiss, self.facing = kiss, facing
        self.clips, self.notes = clips, notes
        self.users = defaultdict(list)
        self.actors = {"$npc", _text(character.get("internal_name")), exported_npc_id(character)} - {""}
        self.by_id = {}
        self.route_frames = {}
        self.action_uses = defaultdict(list)
        self.incomplete = []
        self.route_ids = {}

    def add(self, n, label, target, text="", reply=0):
        if _position(n, self.sheet.frame_count):
            use = ArtworkUse(label, target, text=text, reply=reply)
            if len(self.users[n]) < 256 and use not in self.users[n]:
                self.users[n].append(use)
        elif (self.sheet.kind == "sprite" and type(n) is int and target.startswith("story.")
              and len(self.notes) < 128):
            self.notes.append(f"{label} uses #{n}, outside this sheet. Check the active outfit.")

    def speech(self, text, label, target, reply=0):
        if not isinstance(text, str) or not text.strip() or self.sheet.kind != "portrait":
            return
        # The same box parser as Conversations (default neutral + aliases).
        normalized = text[:16000].replace("\r\n", "\n").replace("\n", "#$b#")
        try:
            pages = dialogue_pages(normalized)
        except ValueError:
            return  # Draft with an excessively long numeric command.
        for i, page in enumerate(pages):
            sample = _text(" ".join(page.lines), 240)
            if sample:
                suffix = f" · Box {i + 1}" if len(pages) > 1 else ""
                self.add(page.portrait, label + suffix, target, sample, reply)

    def portraits(self):
        c = self.character
        for i, row in enumerate(map(_dict, _list(c.get("dialogues")))):
            name = _text(row.get("trigger")) or f"Conversation {i+1}"
            for reply, line in enumerate(dialogue_lines(row)):
                suffix = f" · Reply {reply+1}" if reply else ""
                self.speech(line, name + suffix, f"dialogue.{i}", reply)
        for key in ("dialogues", "spouse_dialogue"):
            for i, row in enumerate(map(_dict, _list(_dict(c.get("life")).get(key)))):
                if row.get("enabled"):
                    self.speech(row.get("text"), _text(row.get("name")) or _display(key), f"life.{key}.{i}")
        for taste, value in _dict(_dict(c.get("gifts")).get("reactions")).items():
            for i, text in enumerate(reaction_lines(value)):
                self.speech(text, f"Gift · {_display(taste)} · Reply {i+1}", f"gifts.reactions.{taste}", i)
        if c.get("romanceable"):
            engagement = c.get("engagement_dialogue")
            lines = engagement.values() if isinstance(engagement, dict) else _list(engagement)
            for i, text in enumerate(lines):
                self.speech(text, f"Engagement · Line {i+1}", "dialogue")

    def stop(self, row, label, target):
        facing = _text(str(row.get("facing", "down"))).lower()
        n = {"up": 8, "right": 4, "down": 0, "left": 12, "0": 8, "1": 4, "2": 0, "3": 12}.get(facing)
        where = _text(row.get("location"))
        when = _text(str(row.get("time", "")))
        title = " · ".join(filter(None, (label, where, when)))
        if self.sheet.kind == "portrait":
            self.speech(row.get("dialogue_text"), title, target)
            return
        self.add(n, title, target)
        clip_id = _text(row.get("animation_clip_id"), 100)
        key = _text(row.get("animation_key"), 100)
        frames = self.route_frames.get(clip_id) or self.route_frames.get(key, ())
        if row.get("behavior_kind") == "animation":
            if action_id := self.route_ids.get(clip_id) or self.route_ids.get(key):
                self.action_uses[action_id].append(ArtworkUse(title, target))
            for i in frames:
                self.add(i, title, target)

    def routes(self):
        if self.owner == "beach":
            return
        c = self.character
        routine = _dict(c.get("routine"))
        # v2 synchronizes its base Spring rule into the legacy schedule.
        # Read only the authoritative source so each stop appears once.
        if routine.get("version") == 2:
            for row in map(_dict, _list(routine.get("rules"))):
                if row.get("enabled", True):
                    for stop in map(_dict, _list(row.get("stops"))):
                        self.stop(stop, _text(row.get("name")) or "Routine", "schedule")
            return
        for i, stop in enumerate(map(_dict, _list(c.get("schedule")))):
            self.stop(stop, f"Stop {i+1}", f"schedule.{i}")
        for i, row in enumerate(map(_dict, _list(_dict(c.get("life")).get("routines")))):
            if row.get("enabled"):
                for j, stop in enumerate(map(_dict, _list(row.get("stops")))):
                    self.stop(stop, _text(row.get("name")) or "Routine", f"life.routines.{i}.stops.{j}.facing")

    def sprites(self):
        c = self.character
        if self.owner == "default":
            self.add(0, "Calendar and social menu", "identity")
        if self.owner != "beach":
            if c.get("romanceable"):
                self.add(self.kiss, "Kiss · Faces " + ("right" if self.facing else "left"), "artwork.kiss")
                gender = c.get("gender") or {"he/him": "Male", "she/her": "Female"}.get(c.get("pronouns"))
                if gender in ("Male", "Female"):
                    start = 48 if gender == "Male" else 36
                    for i in range(start, start+3):
                        self.add(i, "Wedding · Check in game", "identity")

    def project_animations(self):
        # The resort changes textures separately from regular town routines.
        # A town clip at the same index does not identify an island action.
        if self.owner == "beach":
            return
        for clip in self.assets.clips:
            if (_text(clip.target_actor, 240) not in self.actors or clip.placeholder
                    or clip.sheet_ref):
                continue
            if self.sheet.kind == "portrait":
                if getattr(clip, "schedule_dialogue_mode", None) == "line" and self.owner != "beach":
                    self.speech(clip.schedule_dialogue_text, _text(clip.name) or "Routine", "schedule")
                continue
            frames = set()
            action_id = "project:" + clip.id
            phases = (("Opening", getattr(clip, "intro_steps", ())), ("", clip.steps),
                      ("Ending", getattr(clip, "outro_steps", ())))
            missing = tuple(dict.fromkeys(s.frame for _, seq in phases for s in seq
                                          if type(s.frame) is int and not _position(s.frame, self.sheet.frame_count)))
            if missing:
                from .sprite_actions import SpriteAction
                name = _text(clip.name) or "Animation"
                cells = dict.fromkeys(s.frame for _, seq in phases for s in seq if type(s.frame) is int)
                self.incomplete.append(SpriteAction(action_id, name, "Activities",
                                                     tuple((i,) for i in cells), source="Used in project"))
                self.notes.append(f"{name} needs {', '.join('#'+str(i) for i in missing[:8])} on this sheet.")
                continue
            for phase, steps in phases:
                if not steps:
                    continue
                item = replace(clip, name=f"{clip.name} · {phase}", steps=steps, mode="once") if phase else clip
                clean = self.project_clip(item, action_id, phase or "Loop")
                if clean:
                    if not phase:
                        self.by_id[clip.id] = clean
                    frames.update(clean.frames)
                    for i in set(clean.frames):
                        self.add(i, "Animation · " + clean.name, "schedule" if phase else "story")
            self.route_frames[clip.id] = frames
            self.route_ids[clip.id] = action_id
            if key := _text(getattr(clip, "schedule_animation_key", "")):
                self.route_frames[key] = frames
                self.route_ids[key] = action_id

    def project_clip(self, clip, action_id="", phase=""):
        if any(not _position(step.frame, self.sheet.frame_count) for step in clip.steps):
            self.notes.append(f"{_text(clip.name) or 'A clip'} refers to poses outside this sheet.")
            return None
        if (not clip.steps or len(clip.steps) > 256 or clip.mode not in ANIM_MODES
                or type(clip.frame_ms) is not int or not 16 <= clip.frame_ms <= 60000
                or any(type(s.repeat) is not int or not 1 <= s.repeat <= 60 for s in clip.steps)):
            return None
        frames = clip.expanded_frames()
        flags = ("Lying down",) if clip.laying_down else ()
        if clip.extend_source_rect != (0, 0):
            flags += ("Extend source by %d, %d" % clip.extend_source_rect,)
        result = ArtworkClip(_text(clip.name) or "Animation", frames, (clip.frame_ms,)*len(frames),
                             "Used in project", mode=clip.mode, flip=clip.flip, phase=phase,
                             action_id=action_id or f"inline:{len(self.clips)}", offset=clip.pixel_offset,
                             flags=flags)
        self.clips.append(result)
        return result

    def cue(self, cue, label, target):
        if self.sheet.kind != "sprite":
            return
        mode = cue.get("mode", "pose")
        if mode == "animate":
            clip = self.by_id.get(_text(cue.get("clip_id"), 200))
            if not cue.get("clip_id"):
                steps = tuple(FrameStep(s.get("frame"), s.get("repeat", 1))
                              for s in map(_dict, _list(cue.get("inline_steps"))))
                clip = self.project_clip(AnimationClip("", label, steps=steps, frame_ms=cue.get("frame_ms", 180),
                                                       mode=cue.get("anim_mode", "loop"), flip=bool(cue.get("flip"))))
            if clip:
                self.action_uses[clip.action_id].append(ArtworkUse(label, target))
                for i in set(clip.frames):
                    self.add(i, label, target)
        elif mode == "kiss_frame":
            self.add(self.kiss, label, target)
        elif mode in ("pose", "stop"):
            self.add(cue.get("end_frame" if mode == "stop" else "frame"), label, target)

    def beats(self, beats, label, target, swapped=False, depth=0):
        if depth > 20:
            return
        for i, beat in enumerate(map(_dict, _list(beats))):
            title = f"{label} · Beat {i+1}"
            for cue in map(_dict, _list(beat.get("cues"))):
                if _text(cue.get("actor", "$npc"), 240) not in self.actors:
                    continue
                if cue.get("kind") == "outfit" and cue.get("apply_" + self.sheet.kind, True):
                    swapped = bool(cue.get("outfit_id") or cue.get("raw_suffix"))
                if cue.get("kind") == "sprite" and not swapped:
                    self.cue(cue, title, target)
            anchor = _dict(beat.get("anchor", beat))
            if anchor.get("kind") == "choice":
                for option in map(_dict, _list(anchor.get("quick_options"))):
                    self.beats(option.get("beats"), title, target, swapped, depth+1)
            if swapped or _text(anchor.get("actor", "$npc"), 240) not in self.actors:
                continue
            if anchor.get("kind") not in ("choice", "dialogue"):
                continue
            if anchor.get("style") == "split_speak":
                for line in _list(anchor.get("split_texts")):
                    self.speech(line, title, target)
            elif anchor.get("style", "speak") == "speak":
                text = anchor.get("text", "")
                expression = _text(anchor.get("expression"))
                if isinstance(text, str) and expression and not text.endswith(expression):
                    text += expression
                self.speech(text, title, target)
                for option in map(_dict, _list(anchor.get("choices"))):
                    self.speech(option.get("text"), title, target)

    def scene(self, cut, label, target):
        swapped = False
        for actor in map(_dict, _list(cut.get("actors"))):
            if _text(actor.get("actor_id"), 240) in self.actors:
                swapped = bool(actor.get("outfit_id"))
                if not swapped and self.sheet.kind == "sprite":
                    self.add(actor.get("initial_pose_frame"), label + " · Opening", target)
                    if actor.get("initial_clip_id"):
                        self.cue({"mode": "animate", "clip_id": actor["initial_clip_id"]}, label, target)
        self.beats(cut.get("beats"), label, target, swapped)

    def collect(self):
        if self.sheet.kind == "sprite":
            self.sprites()
        else:
            self.portraits()
        self.project_animations()
        self.routes()
        for i, event in enumerate(map(_dict, _list(self.character.get("events")))):
            target = f"story.{i}"
            name = _text(event.get("name")) or f"Heart event {i+1}"
            legacy = _dict(event.get("story"))
            if event.get("status", legacy.get("stage")) != "ready":
                name += " (draft)"
            self.beats(legacy.get("beats"), name, target)
            for j, scene in enumerate(map(_dict, _list(event.get("scenes")))):
                self.scene(scene, f"{name} · Scene {j+1}", target)
            for branch in map(_dict, _dict(event.get("branches")).values()):
                segments = _list(branch.get("segments"))
                self.beats(segments, name + " · Branch", target)
                for segment in map(_dict, segments):
                    if "beats" in segment:
                        self.scene(segment, name + " · Branch", target)
        return {i: tuple(entries) for i, entries in self.users.items()}


def _game_clips(game_root, npc, count, owner, notes):
    """Load only a named reference's own phases. XNB frame IDs omit duration."""
    from .game_scene_assets import asset_path, content_root
    from .xnb_preview import string_dictionary

    try:
        path = asset_path(content_root(game_root), "Data/animationDescriptions")
        descriptions = string_dictionary(_bounded_read(path, 2*1024*1024) or b"")
    except (OSError, ValueError, RuntimeError):
        notes.append("Animation descriptions unavailable for this reference.")
        return
    prefix = npc.casefold() + "_"
    for key, value in descriptions.items():
        if not key.casefold().startswith(prefix):
            continue
        action = key[len(prefix):]
        if (owner == "beach") != action.casefold().startswith("beach_"):
            continue
        for phase, raw in zip(("Opening", "Loop", "Ending"), value.split("/", 3)):
            parts = raw.split()
            if not parts or len(parts) > 2048 or not all(re.fullmatch(r"[0-9]{1,4}", s) for s in parts):
                continue
            frames = tuple(map(int, parts))
            if all(_position(i, count) for i in frames):
                yield ArtworkClip(f"{_display(action)} · {phase}", frames, (150,) * len(frames),
                                  "Game reference", mode="loop" if phase == "Loop" else "once")


def build_artwork_context(sheet: ReviewSheet, document: dict | None = None, project_file=None, *,
                          variant: str | None = None, event_assets=None,
                          game_root=None, reference_npc: str | None = None) -> ArtworkContext:
    """Resolve this sheet's metadata without changing the document or writing files."""
    document = _dict(document)
    character = _dict(document.get("character"))
    artwork = _dict(document.get("artwork"))
    selected = _dict(_dict(artwork.get("variants")).get(variant))
    if variant not in APPEARANCE_VARIANTS or (not selected.get(sheet.kind) and not reference_npc):
        variant = None
    record = _dict((selected if variant else artwork).get(sheet.kind))
    owner = variant or "default"
    n = sheet.frame_count
    sprite = sheet.kind == "sprite"
    labels, groups, pairs, notes = {}, {}, {}, []
    clips = list(_walks(n)) if sprite and sheet.columns == 4 else []
    for i in range(n):
        if not sprite:
            labels[i] = EMOTIONS[i].label if i < len(EMOTIONS) else "Expression"
            groups[i] = "Expressions" if i < 6 else "Other expressions"
        elif i < 16 and i//4 < len(clips):
            labels[i] = groups[i] = clips[i//4].name
        else:
            labels[i] = "Blank" if i in sheet.blank_frames else "Pose"
    if reference_npc:
        if game_root and sprite:
            extras = tuple(_game_clips(game_root, reference_npc, n, owner, notes))
            clips.extend(extras)
        reference = None
        if game_root and sprite:
            from .vanilla_artwork import discover
            reference = discover(game_root, reference_npc, owner, n)
            notes.extend(reference.notes)
            labels.update({i: title for i, title in reference.labels.items() if 0 <= i < n})
        return ArtworkContext(labels, groups, tuple(clips), notes=tuple(dict.fromkeys(notes)), owner=owner,
                              sprite=sprite, blanks=sheet.blank_frames,
                              reference_actions=reference.actions if reference else (),
                              kiss_index=reference.kiss_index if reference and reference.kiss_index is not None else 28,
                              kiss_facing_right=reference.kiss_facing_right if reference else True)

    candidates = []
    if project_file:
        try:
            root = project_path(project_file).parent.resolve()
            candidates = list(_manifests(root, sheet.kind, owner))
        except (OSError, ValueError, RuntimeError):
            candidates = []
    manifests = _matching_manifests(sheet, candidates, record, record.get("selected", "original"))
    artist_index, artist_facing = _artist_data(sheet, manifests, labels, groups, pairs, clips, notes)

    overrides = _dict(_dict(_dict(artwork.get("labels")).get(owner)).get(sheet.kind))
    for i in range(n):
        if title := _text(overrides.get(str(i))):
            labels[i] = title
    try:
        assets = parse_event_assets(event_assets if event_assets is not None else document.get("event_assets"))
    except (TypeError, ValueError, KeyError, IndexError, OverflowError):
        notes.append("Could not read saved animation data. Check Heart events.")
        assets = parse_event_assets(None)
    legacy_row_hints = {}
    if sprite:
        for row, label in assets.sprite_row_labels.items():
            if row >= 4 and _text(label):
                for i in range(row * 4, min(row * 4 + 4, n)):
                    # A legacy row hint can't displace a more specific artist group.
                    # Retain its original contribution to stored review keys.
                    legacy_row_hints[i] = _text(label)
                    groups.setdefault(i, _text(label))
    kiss, facing = character.get("kiss_sprite_index", 28), character.get("kiss_sprite_facing_right", True)
    if type(kiss) is not int or kiss < 0:
        kiss = 28
    if type(facing) is not bool:
        facing = True
    project = _ProjectUses(sheet, character, assets, owner, kiss, facing, clips, notes)
    uses = project.collect()
    from .sprite_actions import read_groups
    return ArtworkContext(labels, groups, tuple(clips), pairs, uses, tuple(dict.fromkeys(notes)),
                          kiss, facing, artist_index, artist_facing, owner, sprite=sprite, blanks=sheet.blank_frames,
                          manual_groups=read_groups(record, sheet) if sprite else (),
                          legacy_row_hints=legacy_row_hints,
                          incomplete_actions=tuple(project.incomplete),
                          action_uses={key: tuple(dict.fromkeys(values)) for key, values in project.action_uses.items()})
