"""Derived gallery actions. A sheet position, a drawing and a playback step are distinct.

The projection has no writer. Only an explicit edit to a creator group writes new
editor metadata. Game bindings and artist clips remain in their original sources.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cached_property
import hashlib
import json
import re

from .artwork_context import ArtworkClip, ArtworkUse, _dict, _list, _text, frame_digests

MOVEMENT = "Movement"
ACTIVITIES = "Activities"
RELATIONSHIPS = "Relationships & festivals"
OTHER = "Other poses"
EMPTY = "Empty slots"
SECTIONS = (MOVEMENT, ACTIVITIES, RELATIONSHIPS, "Events", OTHER, EMPTY)


@dataclass(frozen=True)
class SpriteAction:
    id: str
    name: str
    section: str
    poses: tuple[tuple[int, ...], ...]
    phases: tuple[ArtworkClip, ...] = ()
    source: str = ""
    uses: tuple[ArtworkUse, ...] = ()
    issues: tuple[str, ...] = ()
    estimated: bool = False
    offset: tuple[int, int] = (0, 0)
    flags: tuple[str, ...] = ()

    @cached_property
    def cells(self):
        return tuple(dict.fromkeys(i for pose in self.poses for i in pose))

    @cached_property
    def steps(self):
        return sum(len(c.frames) for c in self.phases)

    @cached_property
    def playable(self):
        return bool(self.phases and self.steps > 1 and self.poses and
                    all(c.frames and len(c.frames) == len(c.durations)
                        and all(type(ms) is int and ms > 0 for ms in c.durations)
                        for c in self.phases))

    @cached_property
    def preview(self):
        """One pass in source order. Loop-only clips keep their own playback mode."""
        if not self.playable:
            return None
        if len(self.phases) == 1:
            return self.phases[0]
        return ArtworkClip(self.name, tuple(i for c in self.phases for i in c.frames),
                           tuple(ms for c in self.phases for ms in c.durations),
                           self.source, self.phases[0].span, "once", self.phases[0].flip)

    def phase_at(self, step):
        for clip in self.phases:
            if step < len(clip.frames):
                return clip
            step -= len(clip.frames)
        return None


def _hash(data):
    return hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()


def animation_key(sheet, owner, action):
    """Approval covers performance and its pixels, independent of headings and layout."""
    parts = [(c.phase, c.frames, c.durations, c.mode, c.span, c.flip) for c in action.phases]
    pixels = frame_digests(sheet)
    return owner + "/" + _hash((action.id, action.offset, action.flags, action.estimated,
                                parts, [(i, pixels[i]) for i in sorted(action.cells)]))


def read_groups(record, sheet):
    record = _dict(record)
    saved = _dict(_dict(record.get("sprite_groups")).get(record.get("selected", "original")))
    if not sheet.source_sha256 or saved.get("sha256") != sheet.source_sha256:
        return ()
    return tuple(g for g in _list(saved.get("groups"))[:128] if isinstance(g, dict))


def store_groups(record, sheet, groups):
    """Bind edits to this exact version. Preserve other versions and existing metadata."""
    record = (dict(record) if isinstance(record, dict)
              else {"original": record, "selected": "original"})
    data = dict(_dict(record.get("sprite_groups")))
    version = record.get("selected", "original")
    if groups:
        data[version] = {"sha256": sheet.source_sha256, "groups": list(groups)}
    else:
        data.pop(version, None)
    if data:
        record["sprite_groups"] = data
    else:
        record.pop("sprite_groups", None)
    return record


def _category(name, default=ACTIVITIES):
    return RELATIONSHIPS if re.search(r"\b(kiss|wedding|festival|flower dance)\b", name, re.I) else default


def _valid_pose(pose, count):
    return (len(pose) in (1, 2) and all(type(i) is int and 0 <= i < count for i in pose)
            and (len(pose) == 1 or pose[0] % 4 != 3 and pose[1] == pose[0] + 1))


def manual_action(group, count):
    name, key = _text(group.get("name")), _text(group.get("id"), 128)
    if not name or not key:
        return None
    section = group.get("section")
    if section not in (ACTIVITIES, RELATIONSHIPS, OTHER):
        section = OTHER
    poses = tuple(tuple(_list(p)) for p in _list(group.get("poses"))[:512])
    valid = tuple(dict.fromkeys(p for p in poses if _valid_pose(p, count)))
    issues = [] if len(valid) == len(poses) else ["Check missing or invalid poses."]
    clips = ()
    if group.get("frames"):
        frames, times = tuple(_list(group.get("frames"))), tuple(_list(group.get("durations")))
        span = group.get("span", 1)
        if (0 < len(frames) <= 4096 and len(times) == len(frames)
                and all(type(ms) is int and 1 <= ms <= 60000 for ms in times)
                and type(span) is int and span in (1, 2)
                and all(type(i) is int and tuple(range(i, i + span)) in valid for i in frames)
                and group.get("mode", "loop") in ("loop", "once")):
            clips = (ArtworkClip(name, frames, times, "My preview", span,
                                 group.get("mode", "loop"), group.get("flip") is True),)
        else:
            issues.append("Check this preview's steps and timing.")
    return SpriteAction("manual:" + key, name, section, valid, clips,
                        "My preview" if clips else "My group", issues=tuple(issues))


def _clips(ctx):
    """Group related phases by original identity before laying out any thumbnails."""
    bundles = defaultdict(list)
    counts = defaultdict(int)
    for clip in ctx.clips:
        if clip.source == "Game reference" and ctx.reference_actions:
            continue
        key = clip.action_id
        if not key:
            stem = _hash((clip.source, clip.name, clip.frames, clip.span, clip.mode, clip.flip))[:20]
            key = f"clip:{stem}:{counts[stem]}"
            counts[stem] += 1
        bundles[key].append(clip)
    for key, parts in bundles.items():
        main = next((c for c in parts if c.phase in ("", "Loop")), parts[0])
        name = main.name
        poses = tuple(dict.fromkeys(tuple(range(i, i+c.span)) for c in parts for i in c.frames))
        if main.source == "Walk":
            section = MOVEMENT
        else:
            # A more specific artist label can identify a festival preview.
            tags = {ctx.groups.get(i, "") for p in poses for i in p}
            if len(tags) == 1 and _category(next(iter(tags))) == RELATIONSHIPS:
                name = next(iter(tags))
            section = _category(name)
        yield SpriteAction(key, name, section, poses, tuple(parts), main.source,
                           uses=ctx.action_uses.get(key, ()), estimated=main.source == "Game reference",
                           offset=main.offset, flags=main.flags)


def resolve_actions(ctx):
    count = len(ctx.labels)
    if not count or not ctx.sprite:
        return ()
    blanks = set(ctx.blanks)
    result, claimed, ids = [], set(), set()

    def add(action):
        if not action or action.id in ids:
            return
        ids.add(action.id)
        poses = tuple(p for p in action.poses if _valid_pose(p, count))
        issues = list(action.issues)
        if len(poses) != len(action.poses) or any(
                not _valid_pose(tuple(range(i, i+c.span)), count)
                for c in action.phases for i in c.frames):
            missing = ", ".join(f"#{i}" for i in action.cells if i < 0 or i >= count)
            issues.append("Missing or invalid pose " + missing)
            action = replace(action, phases=(), poses=poses)
        if action.section != EMPTY and (blanks.intersection(action.cells)):
            issues.append("Transparent artwork at " + ", ".join(
                f"#{i}" for i in action.cells if i in blanks))
        result.append(replace(action, issues=tuple(dict.fromkeys(issues))))
        claimed.update(action.cells)

    for group in ctx.manual_groups:
        add(manual_action(group, count))
    for action in _clips(ctx):
        add(action)
    for action in ctx.reference_actions:
        add(action)
    for action in ctx.incomplete_actions:
        add(action)

    # Character roles can coexist with activities and with each other. Wedding
    # conventions are hints only, so never assign a role from a row number.
    roles = [u for u in ctx.uses.get(ctx.kiss_index, ()) if u.target == "artwork.kiss"]
    already_grouped = ctx.kiss_index in claimed
    if roles:
        mismatch = ctx.artist_kiss_index is not None and (
            ctx.artist_kiss_index, ctx.artist_kiss_facing_right) != (ctx.kiss_index, ctx.kiss_facing_right)
        add(SpriteAction("role:kiss", "Kiss · project" if mismatch else "Kiss", RELATIONSHIPS,
                         ((ctx.kiss_index,),), source="Project setting", uses=tuple(roles),
                         issues=(f"Artist suggests #{ctx.artist_kiss_index}. Check kiss mapping.",) if mismatch else ()))
        if not already_grouped and ctx.groups.get(ctx.kiss_index, "").casefold() not in ("", "kiss"):
            claimed.discard(ctx.kiss_index)

    # Static sets are exact memberships. An unbound transparent slot is never
    # swallowed by a neighboring pose or an artist's reserved row.
    stills = defaultdict(list)
    subgroups = defaultdict(list)
    for i, group in ctx.groups.items():
        if match := re.match(re.escape(group) + r" (left|right|front|back)\b", ctx.labels.get(i, ""), re.I):
            subgroups[group].append(match[1].lower())
    directional = {g for g, faces in subgroups.items() if 1 < len(set(faces)) < len(faces)}
    for i in range(count):
        if i in claimed:
            continue
        left = ctx.pairs.get(i)
        pose = ((left, left+1) if left is not None and _valid_pose((left,left+1), count)
                and not claimed.intersection((left,left+1)) else (i,))
        claimed.update(pose)
        group = ctx.groups.get(i, "")
        if i in blanks and not ctx.uses.get(i) and len(pose) == 1:
            section, name = EMPTY, "Transparent"
        elif group:
            section, name = _category(group), group
            if name.casefold() == "kiss" and roles and i != ctx.kiss_index:
                name = "Kiss · artist"
            # Respect artist-provided subgroups without inferring a sequence.
            label = ctx.labels.get(i, "")
            face = re.match(re.escape(group) + r" (left|right|front|back)\b", label, re.I)
            if face and group in directional and section != RELATIONSHIPS:
                name = group + " " + face[1].lower()
        else:
            scene = next((u for u in ctx.uses.get(i, ()) if u.target.startswith("story.")), None)
            section, name = ("Events", scene.label.split(" · Beat ")[0]) if scene else (OTHER, "Unassigned")
        stills[section, name].append(pose)
    for (section, name), poses in stills.items():
        key = "stills:" + _hash((section, name))[:16]
        add(SpriteAction(key, name, section, tuple(poses), source="Still poses"))

    # Creator order within each section wins. For automatic groups, first source
    # position is just a stable sorting hint, never a membership test.
    def order(item):
        section = SECTIONS.index(item.section) if item.section in SECTIONS else len(SECTIONS)
        return section, -1 if item.id.startswith("manual:") else min(item.cells, default=count)
    return tuple(sorted(result, key=order))
