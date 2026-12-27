"""Read-only sprite references for an explicitly chosen local Stardew install.

Only inspect bounded XNB data. No runtime readers, mod code, or game queries
are executed. A named description is a reference, not proof of a game trigger.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import lru_cache
import hashlib
from pathlib import Path
import re

from .artwork_context import ArtworkClip, ArtworkUse
from .game_scene_assets import content_root, stat_key
from .local_templates import _read_bounded, _safe_path
from .sprite_actions import ACTIVITIES, RELATIONSHIPS, SpriteAction
from .vanilla_story import VANILLA_NPCS, _v2_split_delimited, _v2_tokenize
from .xnb_preview import Reader, XnbError, _xnb_object, decode_xnb, string_dictionary

_GAME = "Game reference"
_FESTIVALS = {
    "spring13": "Egg Festival", "spring24": "Flower Dance",
    "summer11": "Luau", "summer28": "Dance of the Moonlight Jellies",
    "fall16": "Stardew Valley Fair", "fall27": "Spirit's Eve",
    "winter8": "Festival of Ice", "winter25": "Feast of the Winter Star",
}
_PASSIVE_SEASONS = {
    "desertfestival": "spring", "troutderby": "summer",
    "squidfest": "winter", "nightmarket": "winter",
}
_ANIM_KEY = re.compile(r"[A-Za-z0-9_]{1,64}")
_SAFE = re.compile(r"[A-Za-z0-9_ -]{1,100}")
_NORMAL = {"default", "spring", "summer", "fall", "winter"}
_ERRORS = (ValueError, OSError, RuntimeError)


@dataclass(frozen=True)
class VanillaDiscovery:
    actions: tuple[SpriteAction, ...] = ()
    notes: tuple[str, ...] = ()
    labels: dict[int, str] = field(default_factory=dict)
    kiss_index: int | None = None
    kiss_facing_right: bool = True


@dataclass(frozen=True)
class ReferenceInfo:
    npc: str
    owner: str
    asset: str
    frame_width: int = 16
    frame_height: int = 32


@dataclass(frozen=True)
class _Outfit:
    asset: str
    owner: str
    locations: tuple[str, ...]


@dataclass(frozen=True)
class _Character:
    name: str
    texture: str
    size: tuple[int, int]
    outfits: tuple[_Outfit, ...]
    kiss: int | None
    right: bool
    dance_role: str
    patio: tuple[tuple[int, ...], ...]
    offset: tuple[int, int]
    emote: tuple[int, int, int]


class _Characters(Reader):
    """Project Stardew 1.6 CharacterData onto the few fields the gallery uses.

    XNA's reflective payload is positional. Check each reference tag against
    the file's own type table and reject new, incompatible layouts as a whole.
    Value types (including nullable value types) have no type tag.
    """
    def __init__(self, payload):
        types, primary, data = _xnb_object(payload, max_readers=64)
        super().__init__(data)
        self.tags = [None] + [
            re.sub(r", [^\[\]]*", "", t).removeprefix("Microsoft.Xna.Framework.Content.")
            .replace("StardewValley.GameData.Characters.", "").replace("StardewValley.GameData.", "")
            .replace("System.", "") for t in types
        ]
        if self.tags[primary] != "DictionaryReader`2[[String],[CharacterData]]":
            raise XnbError("Expected Data/Characters.")

    def tag(self, kind):
        idx = self.seven()
        if idx >= len(self.tags) or idx and self.tags[idx] != kind:
            raise XnbError("Unrecognized character data layout.")
        return idx != 0

    def obj(self, kind):
        return self.tag(f"ReflectiveReader`1[[{kind}]]")

    def text(self):
        return self.string() if self.tag("StringReader") else ""

    def integer(self):
        return self.number("i")

    def boolean(self):
        val = self.byte()
        if val > 1:
            raise XnbError("Invalid character flag.")
        return bool(val)

    def point(self):
        return self.integer(), self.integer()

    def optional(self, read):
        return read() if self.boolean() else None

    def items(self, kind, read):
        if self.tag(f"ListReader`1[[{kind}]]"):
            return tuple(read() for _ in range(self.count(2048)))
        return ()

    def strings(self):
        if self.tag("DictionaryReader`2[[String],[String]]"):
            for _ in range(self.count(2048)):
                self.text(), self.text()

    def modifier(self):
        if self.obj("QuantityModifier"):
            self.text(), self.text(), self.integer(), self.number("f")
            self.items("Single", lambda: self.number("f"))

    def gift(self):
        if self.obj("GenericSpawnItemDataWithCondition"):
            self.text(), self.text(), self.items("String", self.text), self.optional(self.integer)
            self.take(12)  # stack bounds and quality
            self.text(), self.text(), self.text(), self.integer(), self.boolean()
            for _ in range(2):
                self.items("QuantityModifier", self.modifier), self.integer()
            self.strings(), self.text(), self.text()

    def patio_step(self):
        if self.tag("ArrayReader`1[[Int32]]"):
            return tuple(self.integer() for _ in range(self.count(2)))
        return ()

    def home(self):
        if self.obj("CharacterHomeData"):
            self.text(), self.text(), self.text(), self.point(), self.text()

    def outfit(self):
        if not self.obj("CharacterAppearanceData"):
            return None
        ident, condition, season = self.text(), self.text(), self.optional(self.integer)
        self.boolean(), self.boolean(), self.text()
        asset, island = self.text().replace("\\", "/"), self.boolean()
        self.integer(), self.integer()
        if not re.fullmatch(r"Characters/[A-Za-z0-9_ -]{1,100}", asset):
            return None
        owner = asset.rsplit("_", 1)[-1] if "_" in asset else ident
        if island:
            owner = "beach"
        elif season in range(4):
            owner = ("spring", "summer", "fall", "winter")[season]
        # Only literal positive location conditions in the stock appearance
        # records are useful hints. Never evaluate a game-state query here.
        locations = re.findall(r'(?:^|")LOCATION_NAME Target ([\w]+)(?:$|")', condition, re.I)
        return _Outfit(asset, owner.casefold(), tuple(locations))

    def character(self):
        name = self.text()
        if not name or not self.obj("CharacterData"):
            raise XnbError("Missing character.")
        self.text(), self.optional(self.integer), self.integer(), self.text(), self.integer()
        gender = self.integer()
        self.take(16)  # age, manner, social anxiety, optimism
        self.boolean()
        romance = self.boolean()
        self.text(), self.integer(), self.integer(), self.text()
        self.boolean(), self.boolean(), self.optional(self.boolean), self.text()
        self.optional(self.boolean), self.text(), self.boolean(), self.integer()
        self.text(), self.text(), self.text(), self.integer()
        if self.obj("CharacterSpouseRoomData"):
            self.text(), self.take(16)
        patio, offset = (), (0, 0)
        if self.obj("CharacterSpousePatioData"):
            self.text(), self.take(16)
            patio = self.items("Int32[]", self.patio_step)
            offset = self.point()
        self.items("String", self.text), self.items("String", self.text)
        self.integer(), self.optional(self.integer), self.strings()
        dance = self.optional(self.boolean)
        self.items("GenericSpawnItemDataWithCondition", self.gift)
        self.text(), self.text(), self.boolean(), self.items("CharacterHomeData", self.home)
        texture = self.text() or name
        outfits = tuple(filter(None, self.items("CharacterAppearanceData", self.outfit)))
        self.optional(lambda: self.take(16))
        size = self.point()
        if not all(0 < n <= 512 for n in size):
            raise XnbError("Invalid character geometry.")
        self.boolean(), self.optional(lambda: self.take(16)), self.optional(self.point)
        if self.obj("CharacterShadowData"):
            self.boolean(), self.point(), self.number("f")
        self.point(), self.items("Int32", self.integer)
        kiss, right = self.integer(), self.boolean()
        self.text(), self.integer()
        start, length, ms = self.integer(), self.integer(), self.number("f")
        self.items("String", self.text), self.integer(), self.strings()
        role = ""
        if (romance if dance is None else dance) and gender in (0, 1):
            role = ("Guys", "Girls")[gender]
        emote = (start, length, round(ms) if 1 <= ms <= 60000 else 0)
        return _Character(name, texture, size, outfits, kiss if romance else None,
                          right, role, patio, offset, emote)

    def read(self):
        rows = tuple(self.character() for _ in range(self.count(1024)))
        if self.pos != len(self.data) or len({c.name for c in rows}) != len(rows):
            raise XnbError("Unexpected character data.")
        return rows


def _key(root, relative):
    path = _safe_path(root, relative)
    return stat_key(root, path) if path else None


@lru_cache(maxsize=8)
def _characters(root, key):
    if not key:
        return ()
    return _Characters(_read_bounded(root, Path(key[0]), 2 * 1024 * 1024, None)).read()


def _resolve(npc, owner, rows):
    requested = npc.removeprefix("Characters/").removeprefix("Characters\\")
    owner = (owner or "default").casefold()
    if not _SAFE.fullmatch(requested) or not _SAFE.fullmatch(owner):
        raise XnbError("Unknown character texture.")
    key = requested.casefold()
    row = next((c for c in rows if key in (c.name.casefold(), c.texture.casefold())), None)
    if not row:
        for candidate in rows:
            matching = next((o for o in candidate.outfits if o.asset.casefold() == "characters/" + key), None)
            if matching or key == candidate.texture.casefold() + "_beach":
                row, owner = candidate, matching.owner if matching else "beach"
                break
    if not row:
        for suffix in ("_winter", "_beach"):
            if key.endswith(suffix):
                requested, owner = requested[:-len(suffix)], suffix[1:]
        suffix = "" if owner == "default" else "_" + owner.capitalize()
        return ReferenceInfo(requested, owner, "Characters/" + requested + suffix), None
    if not _SAFE.fullmatch(row.texture):
        raise XnbError("Unsupported character texture.")
    outfit = next((o for o in row.outfits if o.owner == owner), None)
    asset = outfit.asset if outfit else "Characters/" + row.texture + ("_Beach" if owner == "beach" else "")
    return ReferenceInfo(row.name, owner, asset, *row.size), row


def reference_info(game_root, npc: str, owner: str = "default") -> ReferenceInfo:
    """Map an NPC ID or source texture stem to the actual asset and cell size."""
    if not game_root:
        return _resolve(npc, owner, ())[0]
    try:
        root = content_root(game_root)
        rows = _characters(root, _key(root, "Data/Characters.xnb"))
        info = _resolve(npc, owner, rows)[0]
        key = _key(root, info.asset + ".xnb")
        if key:
            return _geometry(root, info, *_dimensions(root, key))
        return info
    except _ERRORS:
        return _resolve(npc, owner, ())[0]


@lru_cache(maxsize=256)
def _dimensions(root, key):
    reader, payload = decode_xnb(_read_bounded(root, Path(key[0]), 2 * 1024 * 1024, None))
    if reader != "Microsoft.Xna.Framework.Content.Texture2DReader":
        raise XnbError("Expected a sprite texture.")
    data = Reader(payload)
    data.number("i")  # SurfaceFormat
    return data.count(8192), data.count(8192)


def _geometry(root, info, width, height):
    # Some event actors use the generic 16×32 CharacterData default, but the
    # script explicitly defines their true geometry when spawning them.
    if width != 4 * info.frame_width:
        _, _, sizes = _events(root, _event_keys(root))
        candidates = sizes.get(info.asset.split("/")[-1].casefold(), set())
        if len(candidates) == 1:
            w, h = next(iter(candidates))
            if width % w == height % h == 0:
                return replace(info, frame_width=w, frame_height=h)
    return info


def reference_catalog(game_root) -> tuple[ReferenceInfo, ...]:
    """List actual local NPC textures, omitting unavailable outfits and placeholders."""
    if not game_root:
        return ()
    root = content_root(game_root)
    try:
        rows = _characters(root, _key(root, "Data/Characters.xnb"))
    except _ERRORS:
        rows = ()
    available = []
    if rows:
        people = {c.name: tuple(o.owner for o in c.outfits) for c in rows}
    else:
        people = {npc["name"]: ("winter",) for npc in VANILLA_NPCS.values()}
    for person in sorted(people):
        seen = set()
        for owner in ("default", *sorted(people[person], key=lambda o: o not in _NORMAL), "beach"):
            try:
                info = _resolve(person, owner, rows)[0]
                key = _key(root, info.asset + ".xnb")
                if info.asset in seen or not key:
                    continue
                width, height = _dimensions(root, key)
                info = _geometry(root, info, width, height)
                if not width or not height or width % info.frame_width or height % info.frame_height:
                    continue
                seen.add(info.asset)
                available.append(info)
            except _ERRORS:
                continue
    return tuple(available)


def _use(label):
    # Read-only references never redirect the creator into a project editor.
    return ArtworkUse(label, "", source=_GAME)


def _poses(indices):
    return tuple((i,) for i in dict.fromkeys(indices))


def _roles(info, row):
    if row is None or info.owner not in _NORMAL:
        return
    prefix = f"game:{info.npc}:role:"
    if row.kiss is not None:
        facing = "right" if row.right else "left"
        yield SpriteAction(prefix + "kiss", "Kiss", RELATIONSHIPS, ((row.kiss,),), source=_GAME,
                           uses=(_use(f"Spouse kiss · faces {facing}"),))
    start, length, ms = row.emote
    if start >= 0 and 1 <= length <= 512 and ms:
        frames = tuple(range(start, start + length))
        key, title = prefix + "emote", "Profile emote"
        clip = ArtworkClip(title, frames, (ms,) * length, _GAME, action_id=key)
        yield SpriteAction(key, title, ACTIVITIES, _poses(frames), (clip,) if length > 1 else (),
                           _GAME, (_use("Hidden gift log emote"),))
    if row.patio and all(step for step in row.patio):
        frames = tuple(step[0] for step in row.patio)
        times = tuple(step[1] if len(step) > 1 else 100 for step in row.patio)
        key, title = prefix + "patio", "Spouse patio"
        clip = ArtworkClip(title, frames, times, _GAME, action_id=key)
        yield SpriteAction(key, title, RELATIONSHIPS, _poses(frames),
                           (clip,) if len(set(frames)) > 1 else (), _GAME,
                           (_use("Spouse patio · SpriteAnimationFrames"),), offset=row.offset)


@lru_cache(maxsize=96)
def _strings(root, key):
    if not key:
        return {}
    return string_dictionary(_read_bounded(root, Path(key[0]), 2 * 1024 * 1024, None), maximum=4096)


def _schedule(root, info, row):
    """Resolve explicit animation keys even when their prefix differs from the actor."""
    sources = [info.npc]
    if info.npc == "Leo":
        sources.append("LeoMainland")
    links = defaultdict(list)
    outfits = {place: o.owner for o in (row.outfits if row else ()) for place in o.locations}
    for name in sources:
        for rule, script in _strings(root, _key(root, f"Characters/schedules/{name}.xnb")).items():
            if rule.endswith("_Replacement"):
                continue
            festival = rule.casefold().removeprefix("marriage_").split("_", 1)[0]
            season = _PASSIVE_SEASONS.get(festival, "")
            place, island = "", False
            for idx, cmd in enumerate(_v2_split_delimited(script, "/")):
                # A quoted line of dialogue is never an animation alias.
                toks = cmd.partition('"')[0].split()
                if len(toks) < 2 or not re.fullmatch(r"a?\d{1,4}", toks[0]):
                    continue
                if toks[1].casefold() == "bed":
                    tail = toks[2:]
                elif re.fullmatch(r"-?\d+", toks[1]):
                    tail = toks[3:]  # Reuse the previous location.
                else:
                    if _SAFE.fullmatch(toks[1]):
                        place = toks[1]
                    tail = toks[4:]
                for token in tail:
                    if token in ("change_beach", "change_normal"):
                        island = token == "change_beach"
                owner = "beach" if island else outfits.get(place, "default")
                for key in dict.fromkeys(tail):
                    if (_ANIM_KEY.fullmatch(key) and not key.isnumeric() and not key.startswith("square_")
                            and key not in ("change_normal", "change_beach")):
                        text = f"{name} · {rule[:40]} · Stop {idx+1} · {place} {toks[0]}"
                        links[key].append((owner, season, _use(text)))
    return links


def _descriptions(root, info, row, notes):
    links = _schedule(root, info, row)
    descriptions = _strings(root, _key(root, "Data/animationDescriptions.xnb"))
    if not descriptions:
        notes.append("No game animation descriptions available.")
        return
    for key in sorted(links.keys() - descriptions.keys()):
        notes.append(f"Schedule references {key}, but its animation description is missing.")
    prefix = info.npc.casefold() + "_"
    for key, description in descriptions.items():
        if not _ANIM_KEY.fullmatch(key) or not (key.casefold().startswith(prefix) or key in links):
            continue
        relevant = [(owner, use) for owner, season, use in links[key]
                    if not season or info.owner in ("default", season)]
        if links[key] and not relevant:
            continue
        owners = {o for o, _ in relevant}
        # An actual schedule is stronger evidence than a key prefix. The
        # stock "vincent_beach" runs in town without changing into swimwear.
        island = ("beach" in owners if owners else
                  key.casefold().startswith(info.npc.casefold() + "_beach_"))
        if info.owner == "beach" and not island:
            continue
        if info.owner in _NORMAL and island and not owners - {"beach"}:
            continue
        if info.owner not in _NORMAL | {"beach"} and info.owner not in owners:
            continue
        # Shared descriptions remain inspectable on the standard layout.
        # Scope their schedule links to the real alternate texture.
        fields = description.split("/")
        flags, offset = [], (0, 0)
        for raw in fields[4:]:
            meta = raw.casefold().strip()
            if meta == "laying_down":
                flags.append("Lying down")
            elif match := re.fullmatch(r"offset\s+([-+]?\d{1,5})\s+([-+]?\d{1,5})", meta):
                offset = (int(match[1]), int(match[2]))
        if owners and not owners.intersection(_NORMAL) and info.owner in _NORMAL:
            for outfit in row.outfits if row else ():
                if outfit.owner in owners:
                    flags.append(outfit.asset.rsplit("_", 1)[-1] + " outfit")
        in_scope = owners - {"beach"} if info.owner in _NORMAL else {info.owner}
        uses = tuple(use for owner, use in relevant if owner in in_scope)
        name = key[len(info.npc) + 1:] if key.casefold().startswith(info.npc.casefold() + "_") else key
        title = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.replace("_", " ")).capitalize()
        if key == "dick_fish":
            title = "Fishing"  # Stock internal alias. Retain the literal key in Used by.
        uid = f"game:{info.npc}:{key}"
        raw_steps = fields[:3]
        parts = tuple(
            (phase, tuple(int(n) for n in text.split() if re.fullmatch(r"\d{1,4}", n) and int(n) <= 4096))
            for phase, text in zip(("Opening", "Loop", "Ending"), raw_steps)
        )
        poses = _poses(i for _, frames in parts for i in frames)
        if not poses:
            notes.append(f"No readable frames in {key}.")
            continue
        # Keep readable poses for inspection, but never play a shortened preview.
        issues = ()
        if (len(raw_steps) != 3 or any(len(s.split()) != len(frames) or len(frames) > 4096
                                      for s, (_, frames) in zip(raw_steps, parts))):
            issues = (f"Check incomplete animation data in {key}.",)
        phases = tuple(
            ArtworkClip(title, frames, (100,) * len(frames), _GAME,
                        mode="loop" if phase == "Loop" else "once", phase=phase, action_id=uid,
                        offset=offset)
            for phase, frames in parts if frames and len(poses) > 1 and not issues
        )
        category = RELATIONSHIPS if "festival" in key else ACTIVITIES
        yield SpriteAction(uid, title, category, poses, phases, _GAME,
                           uses + (_use("Animation definition · " + key),), issues, estimated=bool(phases),
                           offset=offset, flags=tuple(flags))


@dataclass(frozen=True)
class _Cue:
    asset: str
    scene: str
    command: int
    outfit: str
    frames: tuple[int, ...]
    ms: int = 0
    loop: bool = False
    flip: bool = False


def _commands(asset, data, sizes):
    for scene, script in data.items():
        if not re.search(r"\b(?:showFrame|animate|addTemporaryActor)\s", script, re.I):
            continue
        swaps = {}
        title = scene.split("/", 1)[0][:60]
        for i, command in enumerate(_v2_split_delimited(script, "/")):
            args = _v2_tokenize(command)
            if len(args) < 3:
                continue
            verb, who = args[0].casefold(), args[1].casefold()
            if (verb == "addtemporaryactor" and len(args) >= 9 and args[8].casefold() == "character"
                    and all(re.fullmatch(r"[1-9]\d{0,2}", t) for t in args[2:4])):
                sizes[who].add((int(args[2]), int(args[3])))
            elif verb == "changesprite":
                swaps[who] = args[2].casefold()
            elif verb == "showframe" and re.fullmatch(r"\d{1,5}", args[2]):
                yield who, _Cue(asset, title, i, swaps.get(who, ""), (int(args[2]),))
            elif (verb == "animate" and 6 <= len(args) <= 4101
                  and all(b.casefold() in ("true", "false") for b in args[2:4])
                  and all(re.fullmatch(r"\d{1,5}", s) for s in args[4:])
                  and 1 <= int(args[4]) <= 60000):
                yield who, _Cue(asset, title, i, swaps.get(who, ""), tuple(map(int, args[5:])),
                                int(args[4]), args[3].casefold() == "true", args[2].casefold() == "true")


def _event_keys(root):
    keys = []
    for folder in ("Events", "Festivals"):
        path = _safe_path(root, "Data/" + folder, directory=True)
        if not path:
            continue
        for entry in sorted(path.glob("*.xnb")):
            if entry.stem != "FestivalDates" and _SAFE.fullmatch(entry.stem):
                keys.append((folder + "/" + entry.stem, stat_key(root, entry)))
                if len(keys) > 160:
                    raise XnbError("Too many event files.")
    return tuple(keys)


@lru_cache(maxsize=4)
def _events(root, keys):
    by_actor = defaultdict(list)
    sizes = defaultdict(set)
    notes, count = [], 0
    for asset, key in keys:
        try:
            for actor, cue in _commands(asset, _strings(root, key), sizes):
                count += len(cue.frames)
                if count > 100_000:
                    return by_actor, ["Event preview limit reached. Some uses are unknown."], sizes
                by_actor[actor].append(cue)
        except _ERRORS:
            notes.append(f"Could not read {asset}. Some uses are unknown.")
    return by_actor, notes, sizes


def _dance(root, info, role, cues):
    """Project one pass of each ordered dance command. Show the initial pose
    for the explicit setup pauses. Stage movement remains the event's job.
    """
    if len(cues) != 4 or cues[0].ms or not all(c.ms for c in cues[1:]):
        return None
    if any(c.flip for c in cues) or any(c.scene != "mainEvent" for c in cues):
        return None
    script = _strings(root, _key(root, "Data/Festivals/spring24.xnb"))["mainEvent"]
    commands = _v2_split_delimited(script, "/")
    wait = sum(int(match[1]) for cmd in commands[cues[0].command+1:cues[1].command]
               if (match := re.fullmatch(r"pause (\d{1,5})", cmd.strip(), re.I)))
    if not 0 < wait <= 60000:
        return None
    uid, name = f"game:{info.npc}:festival:spring24", "Flower dance"
    parts = []
    for phase, cue in zip(("Opening", "Loop", "Ending"), cues[1:]):
        frames = cue.frames
        durations = (cue.ms,) * len(frames)
        if phase == "Opening":
            frames, durations = cues[0].frames + frames, (wait,) + durations
        parts.append(ArtworkClip(name, frames, durations, _GAME,
                                 mode="loop" if phase == "Loop" else "once", phase=phase, action_id=uid))
    poses = _poses(i for c in cues for i in c.frames)
    uses = tuple(_use(f"Flower Dance · {role} · Command {c.command+1}") for c in cues)
    return SpriteAction(uid, name, RELATIONSHIPS, poses, tuple(parts), _GAME, uses,
                        flags=("One pass per dance command",))


def _event_actions(root, info, row, notes):
    index, errors, _ = _events(root, _event_keys(root))
    notes.extend(errors)
    selected = [c for c in index.get(info.npc.casefold(), ()) if
                (c.outfit == info.owner if c.outfit else info.owner == "default")]
    if row and row.dance_role and info.owner == "default":
        cues = [c for c in index.get(row.dance_role.casefold(), ()) if c.asset == "Festivals/spring24"]
        dance = _dance(root, info, row.dance_role, cues)
        if dance:
            yield dance
        else:
            selected.extend(cues)
    # Keep identical performances compact, but retain every script location.
    # Stills belong to a scene and have no implicit order or timing.
    groups = defaultdict(list)
    for cue in selected:
        animated = len(set(cue.frames)) > 1
        key = (cue.asset, cue.frames, cue.ms, cue.loop, cue.flip) if animated else (cue.asset, cue.scene)
        groups[key].append(cue)
    seen = defaultdict(int)
    for signature, cues in groups.items():
        cue = cues[0]
        key = "game:" + info.npc + ":event:" + hashlib.sha256(repr(signature).encode()).hexdigest()[:20]
        uses = tuple(_use(f"{c.asset} · {c.scene} · Command {c.command+1}" +
                          (f" · #{c.frames[0]}" if len(signature) == 2 else "") +
                          (f" · {c.ms} ms" if c.ms else "") + (" · Flipped" if c.flip else ""))
                     for c in cues)
        folder, location = cue.asset.split("/")
        festival = _FESTIVALS.get(location) if folder == "Festivals" else None
        name = festival if festival else re.sub(r"(?<=[a-z])(?=[A-Z])", " ", location)
        name += " · " + cue.scene
        if len(signature) > 2:
            name += f" · #{cue.frames[0]} · {cue.ms} ms"
            poses = _poses(cue.frames)
            clip = ArtworkClip(name, cue.frames, (cue.ms,) * len(cue.frames), _GAME, flip=cue.flip,
                               mode="loop" if cue.loop else "once", action_id=key)
            phases = (clip,)
        else:
            name += " · Stills"
            poses = _poses(c.frames[0] for c in cues)
            phases = ()
        seen[name] += 1
        if seen[name] > 1:
            name += f" · Take {seen[name]}"
        yield SpriteAction(key, name, "Events", poses, phases, _GAME, uses)


def discover(game_root, npc, owner, count) -> VanillaDiscovery:
    """Index references without changing the game, its content, or any project.

    Invalid indices are deliberately preserved on actions for the common
    resolver's missing-frame check. Only valid indices receive pose labels.
    """
    if not game_root or not npc:
        return VanillaDiscovery(notes=("Game reference unavailable.",))
    notes = []
    try:
        root = content_root(game_root)
        try:
            rows = _characters(root, _key(root, "Data/Characters.xnb"))
        except _ERRORS:
            rows = ()
            notes.append("Character data couldn't be read. Some roles are unknown.")
        info, row = _resolve(npc, owner, rows)
    except _ERRORS:
        return VanillaDiscovery(notes=("Game reference unavailable.",))
    actions = list(_roles(info, row))
    for reader, kind in ((_descriptions, "animations"), (_event_actions, "events")):
        try:
            actions.extend(reader(root, info, row, notes))
        except _ERRORS:
            notes.append(f"Could not read all game {kind}. Some uses are unknown.")
    labels = {}
    for action in actions:
        if ":event:" not in action.id:
            for i in action.cells:
                if 16 <= i < count:
                    labels.setdefault(i, action.name)
    estimate = next((a.phases[0].durations[0] for a in actions if a.estimated), None)
    if estimate:
        notes.append(f"Game animation descriptions omit timing. Preview uses {estimate} ms per step.")
    return VanillaDiscovery(tuple(actions), tuple(notes), labels,
                            row.kiss if row and info.owner in _NORMAL else None, row.right if row else True)
