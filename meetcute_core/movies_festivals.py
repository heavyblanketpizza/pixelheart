"""Stardew Valley 1.6.15 Movie Theater reactions, concessions, and catalog models.

Pure Python with zero Qt dependencies. Provides:
- Complete verified Stardew Valley 1.6.15 offline catalog constants for all
  8 vanilla movies, 9 genre tags, 5 scene ResponsePoint cues, 24 concessions,
  and 13 concession tags.
- Read-only live augmentation via ``load_movie_catalog(game_root)`` that decodes
  ``Data/Movies.xnb``, ``Strings/Movies.xnb``, ``Data/Concessions.xnb``, and
  ``Strings/MovieConcessions.xnb`` when a Stardew Valley install is available,
  falling back cleanly to the bundled catalog otherwise.
- Frozen domain dataclasses (``MovieResponseLine``, ``MovieSpecialResponses``,
  ``MovieReactionRule``, ``ConcessionTastes``, ``MovieTastes``) with lossless
  parse/serialize round-trip and validation.
- Content Patcher 2.x compilers for ``Data/MoviesReactions``,
  ``Data/ConcessionTastes``, ``Characters/Dialogue/<Npc>`` movie invite/reject
  keys, and ``Strings/Characters`` spouse movie invitations.

Festivals remain unified in ``meetcute_core.routine`` and are re-exported here
so downstream callers share a single source of truth.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import copy
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Literal

from .game_scene_assets import content_root
from .local_templates import _read_bounded, _safe_path
from .routine import (
    ACTIVE_FESTIVAL_BY_ID,
    ACTIVE_FESTIVAL_DEFS,
    PASSIVE_FESTIVAL_BY_ID,
    PASSIVE_FESTIVAL_DEFS,
)
from .xnb_preview import MAX_PACKED, Reader, XnbError, _xnb_object, string_dictionary


# === Verified Stardew Valley 1.6.15 Movie & Concession Constants ===

MovieResponse = Literal["love", "like", "dislike", "reject"]
MOVIE_RESPONSES: tuple[MovieResponse, ...] = ("love", "like", "dislike", "reject")
MOVIE_TIER_FALLBACK_TAGS: frozenset[str] = frozenset({
    "love",
    "like",
    "dislike",
    "seen_love",
    "seen_like",
    "seen_dislike",
})
_TIER_FALLBACK_ORDER: dict[str, int] = {
    "seen_love": 0,
    "seen_like": 1,
    "seen_dislike": 2,
    "love": 3,
    "like": 4,
    "dislike": 5,
}

MOVIE_GENRE_TAGS: tuple[str, ...] = (
    "action",
    "art",
    "classic",
    "comedy",
    "documentary",
    "family",
    "horror",
    "romance",
    "sci-fi",
)
VANILLA_MOVIE_GENRE_TAGS = MOVIE_GENRE_TAGS

MOVIE_RESPONSE_POINTS: tuple[str, ...] = (
    "sprout_leave",
    "PK_villain",
    "mysterium_shadow",
    "guyEnters",
    "zuzucityexpress_mind_heart",
)
VANILLA_MOVIE_RESPONSE_POINTS = MOVIE_RESPONSE_POINTS

CONCESSION_TAGS: tuple[str, ...] = (
    "Burger",
    "Candy",
    "Cold",
    "Drink",
    "Fatty",
    "Gourmet",
    "Healthy",
    "Hot",
    "Joja",
    "Salty",
    "Sandwich",
    "Sour",
    "Sweet",
)
VANILLA_CONCESSION_TAGS = CONCESSION_TAGS

MOVIE_REJECT_DIALOGUE_KEYS: tuple[str, ...] = (
    "RejectMovieTicket_DontWantToSeeThatMovie",
    "RejectMovieTicket_AlreadyWatchedThisWeek",
    "RejectMovieTicket_Divorced",
    "RejectMovieTicket_AlreadyInvitedBySomeoneElse",
    "RejectMovieTicket",
)

_SEASON_ENUM: tuple[str, ...] = ("spring", "summer", "fall", "winter")
_MAX_REACTIONS = 128
_MAX_CONCESSIONS_PER_BUCKET = 128
_MAX_TEXT = 2000
_MAX_TAG = 120
_NPC_TOKEN = re.compile(r"(?:\{\{ModId\}\}_)?[A-Za-z][A-Za-z0-9_.-]{0,191}\Z")
_CP_TOKEN = re.compile(r"\{\{")
_PORTRAIT_CMD = re.compile(r"\$(\d+)(?!\d)")
_NPC_PLACEHOLDER = re.compile(r"\$npc(?=\s|/|\Z)")
_LOCALIZED_TEXT_RE = re.compile(r"^\[LocalizedText\s+([^:\]]+):([^\]]+)\]$")
_CANONICAL_MOVIE_TASTES_KEYS = frozenset({
    "version",
    "invite_dialogue",
    "spouse_invite_dialogue",
    "reject_movie_dialogue",
    "reject_dialogues",
    "reactions",
    "concessions",
})
_CANONICAL_REACTION_KEYS = frozenset({
    "id",
    "tag",
    "response",
    "whitelist",
    "special_responses",
    "before_movie",
    "during_movie",
    "after_movie",
})
_CANONICAL_CONCESSION_KEYS = frozenset({"loved", "liked", "disliked"})


class MovieValidationError(ValueError):
    """Raised when movie or concession data fails validation."""

    def __init__(self, issues: list[dict[str, str]] | str):
        if isinstance(issues, str):
            self.issues = [{"level": "error", "field": "movies", "message": issues}]
            super().__init__(issues)
        else:
            self.issues = list(issues)
            message = "; ".join(item["message"] for item in self.issues if item.get("level") == "error")
            super().__init__(message or "Invalid movie tastes data.")


@dataclass(frozen=True)
class VanillaMovieDef:
    id: str
    title: str
    season: str
    tags: tuple[str, ...]
    description: str
    response_points: tuple[str, ...] = ()
    year_mod: int | None = 2
    year_rem: int | None = 0
    sheet_index: int = 0
    seasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.seasons and self.season:
            object.__setattr__(self, "seasons", (self.season,))


@dataclass(frozen=True)
class VanillaConcessionDef:
    id: str
    name: str
    display_name: str
    tags: tuple[str, ...]
    price: int = 0
    sprite_index: int = 0
    description: str = ""


@dataclass(frozen=True)
class MovieCatalog:
    movies: tuple[VanillaMovieDef, ...]
    concessions: tuple[VanillaConcessionDef, ...]
    genre_tags: tuple[str, ...]
    response_points: tuple[str, ...]
    concession_tags: tuple[str, ...]
    source: Literal["bundled", "live"] = "bundled"
    game_content_root: Path | None = None


MoviesCatalog = MovieCatalog


VANILLA_MOVIES: tuple[VanillaMovieDef, ...] = (
    VanillaMovieDef(
        id="spring_movie_0",
        title="The Brave Little Sapling",
        season="spring",
        tags=("family", "comedy"),
        description="An animated family comedy following a small sprout trying to grow into a tree.",
        response_points=("sprout_leave",),
        year_mod=2,
        year_rem=0,
        sheet_index=0,
    ),
    VanillaMovieDef(
        id="spring_movie_1",
        title="Natural Wonders: Exploring Our Vibrant World",
        season="spring",
        tags=("documentary", "family"),
        description="A scenic documentary touring the wildlife and landscapes of the Ferngill Republic.",
        response_points=(),
        year_mod=2,
        year_rem=1,
        sheet_index=6,
    ),
    VanillaMovieDef(
        id="summer_movie_0",
        title="Journey Of The Prairie King: The Motion Picture",
        season="summer",
        tags=("action",),
        description="A big-screen action adaptation of the classic arcade western.",
        response_points=("PK_villain",),
        year_mod=2,
        year_rem=0,
        sheet_index=2,
    ),
    VanillaMovieDef(
        id="summer_movie_1",
        title="Wumbus",
        season="summer",
        tags=("sci-fi", "comedy", "family"),
        description="An offbeat sci-fi comedy about an alien visitor navigating everyday life.",
        response_points=(),
        year_mod=2,
        year_rem=1,
        sheet_index=3,
    ),
    VanillaMovieDef(
        id="fall_movie_0",
        title="Mysterium",
        season="fall",
        tags=("horror", "art"),
        description="An eerie, surreal horror showcase steeped in theatrical illusion.",
        response_points=("mysterium_shadow",),
        year_mod=2,
        year_rem=0,
        sheet_index=1,
    ),
    VanillaMovieDef(
        id="fall_movie_1",
        title="It Howls In The Rain",
        season="fall",
        tags=("horror",),
        description="A suspenseful horror story about youths chasing a strange sound in a storm.",
        response_points=(),
        year_mod=2,
        year_rem=1,
        sheet_index=7,
    ),
    VanillaMovieDef(
        id="winter_movie_0",
        title="The Miracle At Coldstar Ranch",
        season="winter",
        tags=("family", "classic"),
        description="A heartfelt Winter Star holiday classic about a family pulling together.",
        response_points=(),
        year_mod=2,
        year_rem=0,
        sheet_index=5,
    ),
    VanillaMovieDef(
        id="winter_movie_1",
        title="The Zuzu City Express",
        season="winter",
        tags=("classic", "romance"),
        description="A restored classic romance set aboard a train bound for Zuzu City.",
        response_points=("guyEnters", "zuzucityexpress_mind_heart"),
        year_mod=2,
        year_rem=1,
        sheet_index=4,
    ),
)
VANILLA_MOVIE_BY_ID: dict[str, VanillaMovieDef] = {item.id: item for item in VANILLA_MOVIES}


VANILLA_CONCESSIONS: tuple[VanillaConcessionDef, ...] = (
    VanillaConcessionDef("0", "Cotton Candy", "Cotton Candy", ("Sweet", "Candy"), 50, 0),
    VanillaConcessionDef("1", "Jasmine Tea", "Jasmine Tea", ("Drink", "Hot", "Healthy"), 50, 1),
    VanillaConcessionDef("2", "Joja Cola", "Joja Cola", ("Drink", "Cold", "Joja"), 40, 2),
    VanillaConcessionDef("3", "Sour Slimes", "Sour Slimes", ("Sour", "Candy"), 80, 3),
    VanillaConcessionDef("4", "Personal Pizza", "Personal Pizza", ("Hot", "Fatty"), 150, 4),
    VanillaConcessionDef("5", "Nachos", "Nachos", ("Hot", "Salty", "Fatty"), 100, 5),
    VanillaConcessionDef("6", "Salmon Burger", "Salmon Burger", ("Sandwich", "Burger"), 150, 6),
    VanillaConcessionDef("7", "Ice Cream Sandwich", "Ice Cream Sandwich", ("Sandwich", "Sweet", "Cold"), 150, 7),
    VanillaConcessionDef("8", "Popcorn", "Popcorn", ("Hot", "Salty"), 120, 8),
    VanillaConcessionDef("9", "Fries", "Fries", ("Hot", "Salty", "Fatty"), 100, 9),
    VanillaConcessionDef("10", "Chocolate Popcorn", "Chocolate Popcorn", ("Hot", "Sweet"), 130, 10),
    VanillaConcessionDef("11", "Black Licorice", "Black Licorice", (), 25, 11),
    VanillaConcessionDef("12", "Star Cookie", "Star Cookie", ("Sweet",), 150, 12),
    VanillaConcessionDef("13", "Jawbreaker", "Jawbreaker", ("Sweet", "Candy"), 250, 13),
    VanillaConcessionDef("14", "Salted Peanuts", "Salted Peanuts", ("Salty",), 120, 14),
    VanillaConcessionDef("15", "Hummus Snack Pack", "Hummus Snack Pack", ("Healthy",), 90, 15),
    VanillaConcessionDef("16", "Kale Smoothie", "Kale Smoothie", ("Drink", "Healthy"), 120, 16),
    VanillaConcessionDef("17", "Apple Slices", "Apple Slices", ("Sweet", "Healthy"), 100, 17),
    VanillaConcessionDef("18", "Panzanella Salad", "Panzanella Salad", ("Gourmet", "Healthy"), 200, 18),
    VanillaConcessionDef("19", "Truffle Popcorn", "Truffle Popcorn", ("Gourmet", "Salty"), 180, 19),
    VanillaConcessionDef("20", "Cappuccino Mousse Cake", "Cappuccino Mousse Cake", ("Sweet", "Gourmet"), 220, 20),
    VanillaConcessionDef("21", "JojaCorn", "JojaCorn", ("Joja",), 10, 21),
    VanillaConcessionDef("22", "Stardrop Sorbet", "Stardrop Sorbet", ("Sweet", "Gourmet"), 1250, 22),
    VanillaConcessionDef("23", "Rock Candy", "Rock Candy", ("Sweet", "Candy"), 90, 23),
)
VANILLA_CONCESSION_BY_NAME: dict[str, VanillaConcessionDef] = {item.name: item for item in VANILLA_CONCESSIONS}
VANILLA_CONCESSION_BY_ID: dict[str, VanillaConcessionDef] = {item.id: item for item in VANILLA_CONCESSIONS}


BUNDLED_MOVIE_CATALOG = MovieCatalog(
    movies=VANILLA_MOVIES,
    concessions=VANILLA_CONCESSIONS,
    genre_tags=MOVIE_GENRE_TAGS,
    response_points=MOVIE_RESPONSE_POINTS,
    concession_tags=CONCESSION_TAGS,
    source="bundled",
    game_content_root=None,
)


# === Bounded Read-Only XNB Readers for Live 1.6.15 Catalog Augmentation ===

def _resolve_localized(text: str | None, table: Mapping[str, str]) -> str:
    if not text:
        return ""
    match = _LOCALIZED_TEXT_RE.fullmatch(text.strip())
    if match:
        key = match.group(2)
        if key in table:
            return table[key]
    return text


def _read_nullable_str(reader: Reader, types: list[str]) -> str | None:
    index = reader.seven()
    if index == 0:
        return None
    if not 1 <= index <= len(types) or not types[index - 1].startswith("Microsoft.Xna.Framework.Content.StringReader"):
        raise XnbError("Unexpected XNB string reader entry.")
    return reader.string()


def _read_nullable_list(reader: Reader, types: list[str], element_reader) -> list[Any] | None:
    index = reader.seven()
    if index == 0:
        return None
    if not 1 <= index <= len(types) or not types[index - 1].startswith("Microsoft.Xna.Framework.Content.ListReader`1"):
        raise XnbError("Unexpected XNB list reader entry.")
    size = reader.count(10000)
    return [element_reader(reader, types) for _ in range(size)]


def _read_nullable_int(reader: Reader) -> int | None:
    has_value = reader.byte()
    return reader.number("i") if has_value else None


def _read_nullable_str_dict(reader: Reader, types: list[str]) -> dict[str, str] | None:
    index = reader.seven()
    if index == 0:
        return None
    if not 1 <= index <= len(types) or not types[index - 1].startswith("Microsoft.Xna.Framework.Content.DictionaryReader`2"):
        raise XnbError("Unexpected XNB dictionary reader entry.")
    size = reader.count(10000)
    out: dict[str, str] = {}
    for _ in range(size):
        k = _read_nullable_str(reader, types)
        v = _read_nullable_str(reader, types)
        if k is not None and v is not None:
            out[k] = v
    return out


def _read_quantity_modifier(reader: Reader, types: list[str]) -> None:
    index = reader.seven()
    if index == 0:
        return
    if not 1 <= index <= len(types) or "QuantityModifier" not in types[index - 1]:
        raise XnbError("Unexpected XNB QuantityModifier entry.")
    _read_nullable_str(reader, types)  # Id
    _read_nullable_str(reader, types)  # Condition
    reader.number("i")  # Modification
    reader.number("f")  # Amount
    _read_nullable_list(reader, types, lambda r, _t: r.number("f"))  # RandomAmount


def _read_crane_prize(reader: Reader, types: list[str]) -> None:
    index = reader.seven()
    if index == 0:
        return
    if not 1 <= index <= len(types) or "MovieCranePrizeData" not in types[index - 1]:
        raise XnbError("Unexpected XNB MovieCranePrizeData entry.")
    _read_nullable_str(reader, types)  # Id
    _read_nullable_str(reader, types)  # ItemId
    _read_nullable_list(reader, types, _read_nullable_str)  # RandomItemId
    _read_nullable_int(reader)  # MaxItems
    reader.number("i")  # MinStack
    reader.number("i")  # MaxStack
    reader.number("i")  # Quality
    _read_nullable_str(reader, types)  # ObjectInternalName
    _read_nullable_str(reader, types)  # ObjectDisplayName
    _read_nullable_str(reader, types)  # ObjectColor
    reader.number("i")  # ToolUpgradeLevel
    reader.byte()  # IsRecipe
    _read_nullable_list(reader, types, _read_quantity_modifier)  # StackModifiers
    reader.number("i")  # StackModifierMode
    _read_nullable_list(reader, types, _read_quantity_modifier)  # QualityModifiers
    reader.number("i")  # QualityModifierMode
    _read_nullable_str_dict(reader, types)  # ModData
    _read_nullable_str(reader, types)  # PerItemCondition
    _read_nullable_str(reader, types)  # Condition
    reader.number("i")  # Rarity


def _read_movie_scene(reader: Reader, types: list[str]) -> str | None:
    index = reader.seven()
    if index == 0:
        return None
    if not 1 <= index <= len(types) or "MovieScene" not in types[index - 1]:
        raise XnbError("Unexpected XNB MovieScene entry.")
    reader.number("i")  # Image
    _read_nullable_str(reader, types)  # Music
    _read_nullable_str(reader, types)  # Sound
    reader.number("i")  # MessageDelay
    _read_nullable_str(reader, types)  # Script
    _read_nullable_str(reader, types)  # Text
    reader.byte()  # Shake
    response_point = _read_nullable_str(reader, types)
    _read_nullable_str(reader, types)  # Id
    return response_point.strip() if response_point and response_point.strip() else None


def _read_season_enum(reader: Reader, _types: list[str]) -> str:
    value = reader.number("i")
    if 0 <= value < len(_SEASON_ENUM):
        return _SEASON_ENUM[value]
    raise XnbError("Invalid Stardew Season enum value in Data/Movies.")


def _decode_movies_xnb_strict(
    payload: bytes,
    strings: Mapping[str, str],
) -> tuple[VanillaMovieDef, ...]:
    types, primary, data = _xnb_object(payload)
    if "StardewValley.GameData.Movies.MovieData" not in types[primary - 1]:
        raise XnbError("Asset is not Data/Movies.")
    reader = Reader(data)
    count = reader.count(1000)
    movies: list[VanillaMovieDef] = []
    for _ in range(count):
        index = reader.seven()
        if not 1 <= index <= len(types) or "MovieData" not in types[index - 1]:
            raise XnbError("Unexpected XNB MovieData entry.")
        movie_id = (_read_nullable_str(reader, types) or "").strip()
        seasons = tuple(_read_nullable_list(reader, types, _read_season_enum) or ())
        year_mod = _read_nullable_int(reader)
        year_rem = _read_nullable_int(reader)
        _read_nullable_str(reader, types)  # Texture
        sheet_index = reader.number("i")
        title = _resolve_localized(_read_nullable_str(reader, types), strings)
        description = _resolve_localized(_read_nullable_str(reader, types), strings)
        raw_tags = _read_nullable_list(reader, types, _read_nullable_str) or ()
        tags = tuple(tag.strip() for tag in raw_tags if isinstance(tag, str) and tag.strip())
        _read_nullable_list(reader, types, _read_crane_prize)  # CranePrizes
        _read_nullable_list(reader, types, lambda r, _t: r.number("i"))  # ClearDefaultCranePrizes
        raw_scenes = _read_nullable_list(reader, types, _read_movie_scene) or ()
        _read_nullable_str_dict(reader, types)  # CustomFields
        response_points = tuple(dict.fromkeys(rp for rp in raw_scenes if rp))
        if movie_id:
            movies.append(
                VanillaMovieDef(
                    id=movie_id,
                    title=title or movie_id,
                    season=seasons[0] if seasons else "spring",
                    tags=tags,
                    description=description,
                    response_points=response_points,
                    year_mod=year_mod,
                    year_rem=year_rem,
                    sheet_index=sheet_index,
                    seasons=seasons or ("spring",),
                )
            )
    if reader.pos != len(reader.data):
        raise XnbError("Unexpected trailing bytes in Data/Movies.")
    return tuple(movies)


def _decode_concessions_xnb_strict(
    payload: bytes,
    strings: Mapping[str, str],
) -> tuple[VanillaConcessionDef, ...]:
    types, primary, data = _xnb_object(payload)
    if "StardewValley.GameData.Movies.ConcessionItemData" not in types[primary - 1]:
        raise XnbError("Asset is not Data/Concessions.")
    reader = Reader(data)
    count = reader.count(1000)
    concessions: list[VanillaConcessionDef] = []
    for _ in range(count):
        index = reader.seven()
        if not 1 <= index <= len(types) or "ConcessionItemData" not in types[index - 1]:
            raise XnbError("Unexpected XNB ConcessionItemData entry.")
        cid = (_read_nullable_str(reader, types) or "").strip()
        name = (_read_nullable_str(reader, types) or "").strip()
        display_name = _resolve_localized(_read_nullable_str(reader, types), strings) or name
        description = _resolve_localized(_read_nullable_str(reader, types), strings)
        price = reader.number("i")
        _read_nullable_str(reader, types)  # Texture
        sprite_index = reader.number("i")
        raw_tags = _read_nullable_list(reader, types, _read_nullable_str) or ()
        tags = tuple(tag.strip() for tag in raw_tags if isinstance(tag, str) and tag.strip())
        if name:
            concessions.append(
                VanillaConcessionDef(
                    id=cid or name,
                    name=name,
                    display_name=display_name,
                    tags=tags,
                    price=price,
                    sprite_index=sprite_index,
                    description=description,
                )
            )
    if reader.pos != len(reader.data):
        raise XnbError("Unexpected trailing bytes in Data/Concessions.")
    return tuple(concessions)


def _read_xnb_bytes(content_dir: Path, relative: str) -> bytes | None:
    target = _safe_path(content_dir, relative)
    if target is None:
        return None
    try:
        return _read_bounded(content_dir, target, MAX_PACKED, None)
    except (OSError, ValueError):
        return None


def _read_string_table(content_dir: Path, relative: str) -> dict[str, str]:
    payload = _read_xnb_bytes(content_dir, relative)
    if payload is None:
        return {}
    try:
        return string_dictionary(payload)
    except XnbError:
        return {}


def load_movie_catalog(game_root: Path | str | None = None) -> MovieCatalog:
    """Return the Stardew 1.6.15 movie & concession catalog, augmented from live XNBs if connected.

    Always falls back cleanly to the bundled verified 1.6.15 catalog when ``game_root``
    is ``None``, missing, or unreadable.
    """
    if not game_root:
        return BUNDLED_MOVIE_CATALOG
    try:
        content_dir = content_root(game_root)
    except (XnbError, OSError, ValueError, RuntimeError):
        return BUNDLED_MOVIE_CATALOG

    live_movies: tuple[VanillaMovieDef, ...] | None = None
    live_concessions: tuple[VanillaConcessionDef, ...] | None = None

    movies_payload = _read_xnb_bytes(content_dir, "Data/Movies.xnb")
    if movies_payload is not None:
        try:
            movies_strings = _read_string_table(content_dir, "Strings/Movies.xnb")
            live_movies = _decode_movies_xnb_strict(movies_payload, movies_strings)
        except XnbError:
            live_movies = None

    concessions_payload = _read_xnb_bytes(content_dir, "Data/Concessions.xnb")
    if concessions_payload is not None:
        try:
            concession_strings = _read_string_table(content_dir, "Strings/MovieConcessions.xnb")
            live_concessions = _decode_concessions_xnb_strict(concessions_payload, concession_strings)
        except XnbError:
            live_concessions = None

    if not live_movies and not live_concessions:
        return BUNDLED_MOVIE_CATALOG

    # Merge preserving canonical vanilla order first, enriching with live fields,
    # and appending any custom/modded entries found in the live XNB.
    if live_movies:
        live_by_id = {m.id: m for m in live_movies}
        merged_movies: list[VanillaMovieDef] = [
            live_by_id.get(v.id, v) for v in VANILLA_MOVIES
        ]
        seen_movie_ids = {m.id for m in merged_movies}
        merged_movies.extend(m for m in live_movies if m.id not in seen_movie_ids)
        movies = tuple(merged_movies)
    else:
        movies = VANILLA_MOVIES

    if live_concessions:
        live_by_name = {c.name: c for c in live_concessions}
        merged_concessions: list[VanillaConcessionDef] = [
            live_by_name.get(v.name, v) for v in VANILLA_CONCESSIONS
        ]
        seen_names = {c.name for c in merged_concessions}
        merged_concessions.extend(c for c in live_concessions if c.name not in seen_names)
        concessions = tuple(merged_concessions)
    else:
        concessions = VANILLA_CONCESSIONS

    genre_tags = tuple(sorted({*MOVIE_GENRE_TAGS, *(tag for m in movies for tag in m.tags)}))
    response_points = tuple(dict.fromkeys([*MOVIE_RESPONSE_POINTS, *(rp for m in movies for rp in m.response_points)]))
    concession_tags = tuple(sorted({*CONCESSION_TAGS, *(tag for c in concessions for tag in c.tags)}))

    return MovieCatalog(
        movies=movies,
        concessions=concessions,
        genre_tags=genre_tags,
        response_points=response_points,
        concession_tags=concession_tags,
        source="live",
        game_content_root=content_dir,
    )


load_movies_catalog = load_movie_catalog


# === Frozen Domain Dataclasses ===

@dataclass(frozen=True)
class MovieResponseLine:
    text: str = ""
    script: str = ""
    response_point: str = ""

    @property
    def is_empty(self) -> bool:
        return not (self.text.strip() or self.script.strip() or self.response_point.strip())


MovieResponseBeat = MovieResponseLine


@dataclass(frozen=True)
class MovieSpecialResponses:
    before_movie: MovieResponseLine | None = None
    during_movie: MovieResponseLine | None = None
    after_movie: MovieResponseLine | None = None

    @property
    def is_empty(self) -> bool:
        return all(
            line is None or line.is_empty
            for line in (self.before_movie, self.during_movie, self.after_movie)
        )


@dataclass(frozen=True)
class MovieReactionRule:
    id: str = ""
    tag: str = ""
    response: MovieResponse = "like"
    whitelist: tuple[str, ...] = ()
    special_responses: MovieSpecialResponses = field(default_factory=MovieSpecialResponses)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def before_movie(self) -> MovieResponseLine | None:
        return self.special_responses.before_movie

    @property
    def during_movie(self) -> MovieResponseLine | None:
        return self.special_responses.during_movie

    @property
    def after_movie(self) -> MovieResponseLine | None:
        return self.special_responses.after_movie


MovieReactionEntry = MovieReactionRule


@dataclass(frozen=True)
class ConcessionTastes:
    loved: tuple[str, ...] = ()
    liked: tuple[str, ...] = ()
    disliked: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not (self.loved or self.liked or self.disliked)


@dataclass(frozen=True)
class MovieTastes:
    version: int = 1
    invite_dialogue: str = ""
    spouse_invite_dialogue: str = ""
    reject_movie_dialogue: str = ""
    reactions: tuple[MovieReactionRule, ...] = ()
    concessions: ConcessionTastes = field(default_factory=ConcessionTastes)
    reject_dialogues: dict[str, str] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not (
            self.invite_dialogue.strip()
            or self.spouse_invite_dialogue.strip()
            or self.reject_movie_dialogue.strip()
            or any(v.strip() for v in self.reject_dialogues.values())
            or self.reactions
            or not self.concessions.is_empty
        )


# === Text & Boundary Helpers ===

def _valid_text(value: Any, maximum: int = _MAX_TEXT) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= maximum
        and "\x00" not in value
        and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in value)
    )


def _normalize_dialogue_line(text: str) -> str:
    return text.strip().replace("\r\n", "\n").replace("\r", "\n").replace("\n", "#$b#")


def _log_name(npc_id: str, label: str, anchor: str) -> str:
    try:
        from .anchors import format_log_name
        return format_log_name(npc_id, label, anchor)
    except ImportError:
        return f"{npc_id}: {label} [MEETC#TE:{anchor}]"


def _parse_response_line(raw: Any) -> MovieResponseLine | None:
    if raw is None:
        return None
    if isinstance(raw, MovieResponseLine):
        return None if raw.is_empty else raw
    if isinstance(raw, str):
        line = MovieResponseLine(text=raw)
        return None if line.is_empty else line
    if not isinstance(raw, Mapping):
        return None
    text = str(raw.get("text") if "text" in raw else raw.get("Text") or "")
    script = str(raw.get("script") if "script" in raw else raw.get("Script") or "")
    response_point = str(
        raw.get("response_point") if "response_point" in raw else raw.get("ResponsePoint") or ""
    )
    line = MovieResponseLine(text=text, script=script, response_point=response_point)
    return None if line.is_empty else line


def _serialize_response_line(line: MovieResponseLine | None) -> dict[str, str] | None:
    if line is None or line.is_empty:
        return None
    return {
        "text": line.text,
        "script": line.script,
        "response_point": line.response_point,
    }


def _parse_special_responses(raw_rule: Mapping[str, Any]) -> MovieSpecialResponses:
    nested = raw_rule.get("special_responses")
    if nested is None:
        nested = raw_rule.get("SpecialResponses")
    if isinstance(nested, MovieSpecialResponses):
        return nested
    if isinstance(nested, Mapping):
        return MovieSpecialResponses(
            before_movie=_parse_response_line(
                nested.get("before_movie") if "before_movie" in nested else nested.get("BeforeMovie")
            ),
            during_movie=_parse_response_line(
                nested.get("during_movie") if "during_movie" in nested else nested.get("DuringMovie")
            ),
            after_movie=_parse_response_line(
                nested.get("after_movie") if "after_movie" in nested else nested.get("AfterMovie")
            ),
        )
    return MovieSpecialResponses(
        before_movie=_parse_response_line(raw_rule.get("before_movie")),
        during_movie=_parse_response_line(raw_rule.get("during_movie")),
        after_movie=_parse_response_line(raw_rule.get("after_movie")),
    )


def _dedupe_clean(items: Sequence[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = str(item).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


# === Lossless Parse & Serialize ===

def parse_movie_tastes(raw: Mapping[str, Any] | MovieTastes | None) -> MovieTastes:
    """Parse ``character['movies']`` into immutable ``MovieTastes``, preserving unknown keys."""
    if raw is None:
        return MovieTastes()
    if isinstance(raw, MovieTastes):
        return raw
    if not isinstance(raw, Mapping):
        raise MovieValidationError("Movie tastes must be a JSON object.")

    version = raw.get("version", 1)
    if type(version) is not int:
        version = 1

    reactions_list: list[MovieReactionRule] = []
    raw_reactions = raw.get("reactions", ())
    if isinstance(raw_reactions, Sequence) and not isinstance(raw_reactions, (str, bytes)):
        for item in raw_reactions:
            if isinstance(item, MovieReactionRule):
                reactions_list.append(item)
                continue
            if not isinstance(item, Mapping):
                continue
            raw_wl = item.get("whitelist", item.get("Whitelist", ()))
            whitelist = (
                tuple(str(w) for w in raw_wl if isinstance(w, str))
                if isinstance(raw_wl, Sequence) and not isinstance(raw_wl, (str, bytes))
                else ()
            )
            extra_rule = {
                k: copy.deepcopy(v)
                for k, v in item.items()
                if k not in _CANONICAL_REACTION_KEYS and k not in {"Id", "Tag", "Response", "Whitelist", "SpecialResponses"}
            }
            reactions_list.append(
                MovieReactionRule(
                    id=str(item.get("id", item.get("Id", "")) or ""),
                    tag=str(item.get("tag", item.get("Tag", "")) or ""),
                    response=str(item.get("response", item.get("Response", "like")) or "like"),  # type: ignore[arg-type]
                    whitelist=whitelist,
                    special_responses=_parse_special_responses(item),
                    extra=extra_rule,
                )
            )

    raw_conc = raw.get("concessions")
    if isinstance(raw_conc, ConcessionTastes):
        concessions = raw_conc
    elif isinstance(raw_conc, Mapping):
        def _bucket(key: str) -> tuple[str, ...]:
            val = raw_conc.get(key, ())
            if isinstance(val, Sequence) and not isinstance(val, (str, bytes)):
                return tuple(str(x) for x in val if isinstance(x, str))
            return ()

        extra_conc = {
            k: copy.deepcopy(v)
            for k, v in raw_conc.items()
            if k not in _CANONICAL_CONCESSION_KEYS
        }
        concessions = ConcessionTastes(
            loved=_bucket("loved"),
            liked=_bucket("liked"),
            disliked=_bucket("disliked"),
            extra=extra_conc,
        )
    else:
        concessions = ConcessionTastes()

    raw_rejects = raw.get("reject_dialogues")
    reject_dialogues: dict[str, str] = {}
    if isinstance(raw_rejects, Mapping):
        for k, v in raw_rejects.items():
            if isinstance(k, str) and isinstance(v, str):
                reject_dialogues[k] = v

    extra_top = {
        k: copy.deepcopy(v)
        for k, v in raw.items()
        if k not in _CANONICAL_MOVIE_TASTES_KEYS
    }

    return MovieTastes(
        version=version,
        invite_dialogue=str(raw.get("invite_dialogue", "") or ""),
        spouse_invite_dialogue=str(raw.get("spouse_invite_dialogue", "") or ""),
        reject_movie_dialogue=str(raw.get("reject_movie_dialogue", "") or ""),
        reactions=tuple(reactions_list),
        concessions=concessions,
        reject_dialogues=reject_dialogues,
        extra=extra_top,
    )


def serialize_movie_tastes(tastes: MovieTastes | Mapping[str, Any] | None) -> dict[str, Any]:
    """Serialize ``MovieTastes`` to canonical ``character['movies']`` JSON losslessly."""
    model = parse_movie_tastes(tastes)
    out: dict[str, Any] = copy.deepcopy(model.extra) if model.extra else {}
    out["version"] = model.version
    out["invite_dialogue"] = model.invite_dialogue
    out["spouse_invite_dialogue"] = model.spouse_invite_dialogue
    out["reject_movie_dialogue"] = model.reject_movie_dialogue
    if model.reject_dialogues:
        out["reject_dialogues"] = dict(model.reject_dialogues)

    serialized_reactions: list[dict[str, Any]] = []
    for rule in model.reactions:
        entry: dict[str, Any] = copy.deepcopy(rule.extra) if rule.extra else {}
        entry["id"] = rule.id
        entry["tag"] = rule.tag
        entry["response"] = rule.response
        entry["whitelist"] = list(rule.whitelist)
        entry["special_responses"] = {
            "before_movie": _serialize_response_line(rule.special_responses.before_movie),
            "during_movie": _serialize_response_line(rule.special_responses.during_movie),
            "after_movie": _serialize_response_line(rule.special_responses.after_movie),
        }
        serialized_reactions.append(entry)
    out["reactions"] = serialized_reactions

    conc_out: dict[str, Any] = copy.deepcopy(model.concessions.extra) if model.concessions.extra else {}
    conc_out["loved"] = list(model.concessions.loved)
    conc_out["liked"] = list(model.concessions.liked)
    conc_out["disliked"] = list(model.concessions.disliked)
    out["concessions"] = conc_out
    return out


# === Boundary & Semantic Validation ===

def movies_structure_issues(raw: Any) -> list[dict[str, str]]:
    """Validate raw ``character['movies']`` JSON structure at system boundaries."""
    issues: list[dict[str, str]] = []

    def add(field_name: str, message: str) -> None:
        issues.append({"level": "error", "field": "movies" + ("." + field_name if field_name else ""), "message": message})

    if raw is None:
        return issues
    if not isinstance(raw, Mapping):
        add("", "Movie tastes must be a JSON object.")
        return issues
    if "version" in raw and (type(raw["version"]) is not int or raw["version"] != 1):
        add("version", "Movie tastes version must be 1.")
    for key in ("invite_dialogue", "spouse_invite_dialogue", "reject_movie_dialogue"):
        if key in raw and not _valid_text(raw[key], _MAX_TEXT):
            add(key, f"Enter valid text of at most {_MAX_TEXT} characters.")
    if "reject_dialogues" in raw:
        rd = raw["reject_dialogues"]
        if not isinstance(rd, Mapping) or len(rd) > 16:
            add("reject_dialogues", "reject_dialogues must map rejection keys to text.")
        else:
            for k, v in rd.items():
                if not isinstance(k, str) or k not in MOVIE_REJECT_DIALOGUE_KEYS:
                    add(f"reject_dialogues.{k}", "Choose a supported Stardew RejectMovieTicket key.")
                elif not _valid_text(v, _MAX_TEXT):
                    add(f"reject_dialogues.{k}", f"Enter valid text of at most {_MAX_TEXT} characters.")
    if "reactions" in raw:
        rx = raw["reactions"]
        if not isinstance(rx, list) or len(rx) > _MAX_REACTIONS:
            add("reactions", f"Use a list with up to {_MAX_REACTIONS} movie reactions.")
        else:
            for idx, entry in enumerate(rx):
                prefix = f"reactions.{idx}"
                if not isinstance(entry, Mapping):
                    add(prefix, "Each movie reaction must be an object.")
                    continue
                if "id" in entry and not _valid_text(entry["id"], 100):
                    add(f"{prefix}.id", "Reaction ID must be valid text of at most 100 characters.")
                if "tag" in entry and not _valid_text(entry["tag"], _MAX_TAG):
                    add(f"{prefix}.tag", f"Reaction tag must be valid text of at most {_MAX_TAG} characters.")
                if "response" in entry and (not isinstance(entry["response"], str) or entry["response"] not in MOVIE_RESPONSES):
                    add(f"{prefix}.response", "Choose one of: love, like, dislike, reject.")
                if "whitelist" in entry:
                    wl = entry["whitelist"]
                    if not isinstance(wl, list) or len(wl) > 32:
                        add(f"{prefix}.whitelist", "Whitelist must be a list of up to 32 NPC IDs.")
                    else:
                        for wi, w in enumerate(wl):
                            if not _valid_text(w, 192) or not w.strip():
                                add(f"{prefix}.whitelist.{wi}", "Each whitelist entry must be a nonempty NPC ID.")
                sr = entry.get("special_responses")
                if sr is not None:
                    if not isinstance(sr, Mapping):
                        add(f"{prefix}.special_responses", "special_responses must be an object.")
                    else:
                        for slot in ("before_movie", "during_movie", "after_movie"):
                            val = sr.get(slot)
                            if val is None:
                                continue
                            if not isinstance(val, Mapping):
                                add(f"{prefix}.special_responses.{slot}", "Each special response beat must be an object.")
                                continue
                            for sfield, limit in (("text", _MAX_TEXT), ("script", _MAX_TEXT), ("response_point", _MAX_TAG)):
                                if sfield in val and val[sfield] is not None and not _valid_text(val[sfield], limit):
                                    add(
                                        f"{prefix}.special_responses.{slot}.{sfield}",
                                        f"Enter valid text of at most {limit} characters.",
                                    )
    if "concessions" in raw and raw["concessions"] is not None:
        conc = raw["concessions"]
        if not isinstance(conc, Mapping):
            add("concessions", "Concession tastes must be an object.")
        else:
            for bucket in ("loved", "liked", "disliked"):
                if bucket not in conc:
                    continue
                items = conc[bucket]
                if not isinstance(items, list) or len(items) > _MAX_CONCESSIONS_PER_BUCKET:
                    add(f"concessions.{bucket}", f"Use a list with up to {_MAX_CONCESSIONS_PER_BUCKET} concession entries.")
                else:
                    for ci, item in enumerate(items):
                        if not _valid_text(item, _MAX_TAG) or not item.strip():
                            add(f"concessions.{bucket}.{ci}", "Each concession entry must be nonempty text.")
    return issues


def _check_dialogue_text(
    text: str,
    field_name: str,
    *,
    portrait_frames: int | None,
    add,
) -> None:
    if not text:
        return
    if not _valid_text(text, _MAX_TEXT):
        add("error", field_name, f"Enter valid text of at most {_MAX_TEXT} characters.")
        return
    if _CP_TOKEN.search(text):
        add("error", field_name, "Do not embed raw Content Patcher '{{...}}' tokens inside dialogue text.")
    if portrait_frames is not None:
        for match in _PORTRAIT_CMD.finditer(text):
            idx = int(match.group(1))
            if idx >= portrait_frames:
                add(
                    "error",
                    field_name,
                    f"Portrait expression '${idx}' exceeds this character's {portrait_frames}-frame portrait sheet.",
                )


def validate_movie_tastes(
    tastes: MovieTastes | Mapping[str, Any] | None,
    *,
    portrait_frames: int | None = None,
    catalog: MovieCatalog | None = None,
) -> list[dict[str, str]]:
    """Validate ``MovieTastes`` for Stardew Valley 1.6.15 correctness and authoring traps."""
    issues: list[dict[str, str]] = []

    def add(level: str, field_name: str, message: str) -> None:
        issues.append({"level": level, "field": "movies" + ("." + field_name if field_name else ""), "message": message})

    if tastes is None:
        return issues

    if isinstance(tastes, Mapping):
        structural = movies_structure_issues(tastes)
        if structural:
            return structural
        model = parse_movie_tastes(tastes)
    elif isinstance(tastes, MovieTastes):
        model = tastes
    else:
        add("error", "", "Movie tastes must be a MovieTastes instance or mapping.")
        return issues

    active_catalog = catalog or BUNDLED_MOVIE_CATALOG
    movies_by_id = {m.id: m for m in active_catalog.movies}
    known_concession_names = {c.name for c in active_catalog.concessions}
    known_concession_tags = set(active_catalog.concession_tags)

    if type(model.version) is not int or model.version != 1:
        add("error", "version", "Movie tastes version must be 1.")

    _check_dialogue_text(model.invite_dialogue, "invite_dialogue", portrait_frames=portrait_frames, add=add)
    _check_dialogue_text(model.spouse_invite_dialogue, "spouse_invite_dialogue", portrait_frames=portrait_frames, add=add)
    _check_dialogue_text(model.reject_movie_dialogue, "reject_movie_dialogue", portrait_frames=portrait_frames, add=add)

    for rk, rv in model.reject_dialogues.items():
        if rk not in MOVIE_REJECT_DIALOGUE_KEYS:
            add("error", f"reject_dialogues.{rk}", "Choose a supported Stardew RejectMovieTicket key.")
        else:
            _check_dialogue_text(rv, f"reject_dialogues.{rk}", portrait_frames=portrait_frames, add=add)

    seen_keys: set[tuple[str, tuple[str, ...]]] = set()
    has_reject_rule = False

    for idx, rule in enumerate(model.reactions):
        prefix = f"reactions.{idx}"
        tag = rule.tag.strip()
        if not tag or not _valid_text(rule.tag, _MAX_TAG):
            add("error", f"{prefix}.tag", "Each movie reaction needs a nonempty movie ID, genre tag, '*', or tier tag.")
            continue
        if rule.response not in MOVIE_RESPONSES:
            add("error", f"{prefix}.response", "Choose one of: love, like, dislike, reject.")
        elif rule.response == "reject":
            has_reject_rule = True

        if tag in MOVIE_TIER_FALLBACK_TAGS and rule.response != "like":
            add(
                "warning",
                f"{prefix}.response",
                f"Fallback tier row '{tag}' is exported with Response='like' per Stardew 1.6.15 convention so it never hijacks movie taste matching.",
            )

        cleaned_wl: list[str] = []
        seen_wl: set[str] = set()
        for wi, npc_token in enumerate(rule.whitelist):
            tok = npc_token.strip()
            if not tok or not _NPC_TOKEN.fullmatch(tok):
                add("error", f"{prefix}.whitelist.{wi}", f"Invalid whitelist NPC identifier '{npc_token}'.")
            elif tok in seen_wl:
                add("error", f"{prefix}.whitelist.{wi}", f"Duplicate whitelist NPC '{tok}'.")
            else:
                seen_wl.add(tok)
                cleaned_wl.append(tok)

        dedupe_key = (tag, tuple(sorted(cleaned_wl)))
        if dedupe_key in seen_keys:
            add(
                "error",
                f"{prefix}.tag",
                f"Duplicate movie reaction rule for tag '{tag}' with the same whitelist; Stardew only evaluates the first matching rule.",
            )
        else:
            seen_keys.add(dedupe_key)

        movie_def = movies_by_id.get(tag)
        for slot_name, line in (
            ("before_movie", rule.special_responses.before_movie),
            ("during_movie", rule.special_responses.during_movie),
            ("after_movie", rule.special_responses.after_movie),
        ):
            if line is None or line.is_empty:
                continue
            slot_prefix = f"{prefix}.special_responses.{slot_name}"
            _check_dialogue_text(line.text, f"{slot_prefix}.text", portrait_frames=portrait_frames, add=add)
            if line.script.strip():
                if not _valid_text(line.script, _MAX_TEXT):
                    add("error", f"{slot_prefix}.script", f"Enter valid script text of at most {_MAX_TEXT} characters.")
                elif "\n" in line.script or "\r" in line.script:
                    add("error", f"{slot_prefix}.script", "Movie reaction scripts must be a single slash-delimited line.")
                elif line.script.count('"') % 2 != 0:
                    add("error", f"{slot_prefix}.script", "Movie reaction script has an unclosed double quote.")
            rp = line.response_point.strip()
            if rp:
                if any(ch.isspace() for ch in rp):
                    add("error", f"{slot_prefix}.response_point", "ResponsePoint cue cannot contain whitespace.")
                elif slot_name != "during_movie":
                    add(
                        "warning",
                        f"{slot_prefix}.response_point",
                        "Stardew only triggers ResponsePoint cues on DuringMovie reactions.",
                    )
                elif movie_def is not None and rp not in movie_def.response_points:
                    valid_hint = ", ".join(movie_def.response_points) if movie_def.response_points else "none"
                    add(
                        "warning",
                        f"{slot_prefix}.response_point",
                        f"'{rp}' is not a scene ResponsePoint on '{movie_def.title}' (valid cues: {valid_hint}).",
                    )

    if has_reject_rule and not model.reject_movie_dialogue.strip() and "RejectMovieTicket_DontWantToSeeThatMovie" not in model.reject_dialogues:
        add(
            "warning",
            "reject_movie_dialogue",
            "A movie reaction uses response='reject', but reject_movie_dialogue is blank; Stardew will use generic rejection text.",
        )

    # Concession bucket checks
    bucket_sets: dict[str, set[str]] = {}
    for bucket_name in ("loved", "liked", "disliked"):
        entries = getattr(model.concessions, bucket_name)
        seen_bucket: set[str] = set()
        for ci, item in enumerate(entries):
            cleaned = item.strip()
            if not cleaned or not _valid_text(item, _MAX_TAG):
                add("error", f"concessions.{bucket_name}.{ci}", "Each concession entry must be nonempty text.")
                continue
            seen_bucket.add(cleaned)
            if cleaned not in known_concession_names and cleaned not in known_concession_tags:
                add(
                    "warning",
                    f"concessions.{bucket_name}.{ci}",
                    f"'{cleaned}' is not a vanilla concession name or tag (it will still export for modded concessions).",
                )
        bucket_sets[bucket_name] = seen_bucket

    for higher, lower in (("loved", "liked"), ("loved", "disliked"), ("liked", "disliked")):
        overlap = sorted(bucket_sets[higher] & bucket_sets[lower])
        for entry in overlap:
            add(
                "warning",
                f"concessions.{lower}",
                f"Concession '{entry}' appears in both {higher} and {lower}; Stardew evaluates {higher} first.",
            )

    return issues


def movies_issues(
    character: Mapping[str, Any],
    *,
    portrait_frames: int | None = None,
    catalog: MovieCatalog | None = None,
) -> list[dict[str, str]]:
    """Export-level validation helper accepting a full character dict."""
    if not isinstance(character, Mapping) or "movies" not in character or character["movies"] is None:
        return []
    return validate_movie_tastes(
        character["movies"],
        portrait_frames=portrait_frames,
        catalog=catalog,
    )


# === Stardew Valley 1.6.15 Content Patcher 2.x Compilers ===

def _reaction_sort_key(rule: MovieReactionRule, original_index: int) -> tuple[int, int, int, int]:
    """Deterministic Stardew 1.6.15 first-match-wins ordering.

    Order:
    0. Specific movie IDs (with whitelist first, then without whitelist)
    1. Genre tags (with whitelist first, then without whitelist)
    2. Wildcard '*' (with whitelist first, then without whitelist)
    3. Response-tier fallback rows: seen_love, seen_like, seen_dislike, love, like, dislike
    """
    tag = rule.tag.strip()
    has_whitelist_rank = 0 if any(w.strip() for w in rule.whitelist) else 1
    if tag in _TIER_FALLBACK_ORDER:
        return (3, _TIER_FALLBACK_ORDER[tag], has_whitelist_rank, original_index)
    if tag == "*":
        return (2, 0, has_whitelist_rank, original_index)
    if tag in MOVIE_GENRE_TAGS:
        return (1, 0, has_whitelist_rank, original_index)
    return (0, 0, has_whitelist_rank, original_index)


def _compile_script(script: str, npc_internal_name: str) -> str | None:
    cleaned = script.strip()
    if not cleaned:
        return None
    expanded = _NPC_PLACEHOLDER.sub(npc_internal_name, cleaned)
    if not expanded.startswith("/"):
        expanded = "/" + expanded
    return expanded


def _compile_response_line(
    line: MovieResponseLine | None,
    npc_internal_name: str,
) -> dict[str, str | None] | None:
    if line is None or line.is_empty:
        return None
    rp = line.response_point.strip() or None
    script = _compile_script(line.script, npc_internal_name)
    text = _normalize_dialogue_line(line.text) or None
    return {
        "ResponsePoint": rp,
        "Script": script,
        "Text": text,
    }


def _safe_reaction_id(rule: MovieReactionRule, seen_ids: set[str]) -> str:
    candidate = rule.id.strip()
    if not candidate:
        slug = re.sub(r"[^A-Za-z0-9_]+", "_", rule.tag.strip()).strip("_") or "rule"
        candidate = f"reaction_{slug}"
    if candidate not in seen_ids:
        seen_ids.add(candidate)
        return candidate
    suffix = 2
    while f"{candidate}_{suffix}" in seen_ids:
        suffix += 1
    unique = f"{candidate}_{suffix}"
    seen_ids.add(unique)
    return unique


def _require_npc_internal_name(npc_internal_name: str) -> str:
    if not isinstance(npc_internal_name, str) or not npc_internal_name.strip():
        raise MovieValidationError("A nonempty npc_internal_name is required to compile movie patches.")
    return npc_internal_name.strip()


def compile_movies_reactions_entry(
    tastes: MovieTastes | Mapping[str, Any],
    npc_internal_name: str,
) -> dict[str, Any] | None:
    """Compile a Stardew 1.6.15 ``Data/MoviesReactions`` ``MovieCharacterReaction`` object.

    Returns ``None`` if no reactions are authored. Emits canonical ``Id`` casing
    (capital ``I``, lowercase ``d``) and strictly orders specific movie IDs before
    genre tags, ``*``, and fallback tier ``SpecialResponses`` rows.
    """
    npc_id = _require_npc_internal_name(npc_internal_name)
    model = parse_movie_tastes(tastes)
    issues = [item for item in validate_movie_tastes(model) if item["level"] == "error"]
    if issues:
        raise MovieValidationError(issues)
    if not model.reactions:
        return None

    ordered = [
        rule
        for _, rule in sorted(
            enumerate(model.reactions),
            key=lambda pair: _reaction_sort_key(pair[1], pair[0]),
        )
    ]

    compiled_reactions: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for rule in ordered:
        tag = rule.tag.strip()
        response = "like" if tag in MOVIE_TIER_FALLBACK_TAGS else rule.response
        whitelist = [w.strip() for w in rule.whitelist if w.strip()]
        special: dict[str, Any] | None
        if rule.special_responses.is_empty:
            special = None
        else:
            special = {
                "BeforeMovie": _compile_response_line(rule.special_responses.before_movie, npc_id),
                "DuringMovie": _compile_response_line(rule.special_responses.during_movie, npc_id),
                "AfterMovie": _compile_response_line(rule.special_responses.after_movie, npc_id),
            }
        compiled_reactions.append({
            "Tag": tag,
            "Response": response,
            "Whitelist": whitelist,
            "SpecialResponses": special,
            "Id": _safe_reaction_id(rule, seen_ids),
        })

    return {
        "NPCName": npc_id,
        "Reactions": compiled_reactions,
    }


def compile_concession_tastes_entry(
    tastes: MovieTastes | Mapping[str, Any],
    npc_internal_name: str,
) -> dict[str, Any] | None:
    """Compile a Stardew 1.6.15 ``Data/ConcessionTastes`` ``ConcessionTaste`` object.

    Returns ``None`` if no concession tastes are authored.
    """
    npc_id = _require_npc_internal_name(npc_internal_name)
    model = parse_movie_tastes(tastes)
    issues = [item for item in validate_movie_tastes(model) if item["level"] == "error"]
    if issues:
        raise MovieValidationError(issues)
    if model.concessions.is_empty:
        return None
    return {
        "Name": npc_id,
        "LovedTags": _dedupe_clean(model.concessions.loved),
        "LikedTags": _dedupe_clean(model.concessions.liked),
        "DislikedTags": _dedupe_clean(model.concessions.disliked),
    }


def compile_movie_patches(
    tastes: MovieTastes | Mapping[str, Any] | None,
    npc_internal_name: str,
    *,
    mod_id: str = "{{ModId}}",
) -> list[dict[str, Any]]:
    """Compile ordered Content Patcher 2.x ``EditData`` patches for Movies & Concessions.

    Emits:
    1. ``Data/MoviesReactions`` keyed at ``Entries[npc_internal_name]`` (matching ``NPCName``)
    2. ``Data/ConcessionTastes`` keyed at ``Entries[npc_internal_name]`` (matching ``Name``)
    3. ``Characters/Dialogue/<npc_internal_name>`` for ``MovieInvitation`` and
       ``RejectMovieTicket_*`` keys when authored
    4. ``Strings/Characters`` for ``MovieInvite_Spouse_<npc_internal_name>`` when authored
    """
    if tastes is None:
        return []
    npc_id = _require_npc_internal_name(npc_internal_name)
    _ = mod_id  # Reserved for caller symmetry; npc_internal_name carries canonical mod prefix.
    model = parse_movie_tastes(tastes)
    issues = [item for item in validate_movie_tastes(model) if item["level"] == "error"]
    if issues:
        raise MovieValidationError(issues)

    patches: list[dict[str, Any]] = []

    reactions_entry = compile_movies_reactions_entry(model, npc_id)
    if reactions_entry is not None:
        patches.append({
            "LogName": _log_name(npc_id, "Movie reactions", "movie:"),
            "Action": "EditData",
            "Target": "Data/MoviesReactions",
            "Entries": {npc_id: reactions_entry},
        })

    concessions_entry = compile_concession_tastes_entry(model, npc_id)
    if concessions_entry is not None:
        patches.append({
            "LogName": _log_name(npc_id, "Movie concession tastes", "movie:concessions"),
            "Action": "EditData",
            "Target": "Data/ConcessionTastes",
            "Entries": {npc_id: concessions_entry},
        })

    dialogue_entries: dict[str, str] = {}
    if model.invite_dialogue.strip():
        dialogue_entries["MovieInvitation"] = _normalize_dialogue_line(model.invite_dialogue)
    if model.reject_movie_dialogue.strip():
        dialogue_entries["RejectMovieTicket_DontWantToSeeThatMovie"] = _normalize_dialogue_line(
            model.reject_movie_dialogue
        )
    for reject_key in MOVIE_REJECT_DIALOGUE_KEYS:
        value = model.reject_dialogues.get(reject_key, "")
        if value.strip() and reject_key not in dialogue_entries:
            dialogue_entries[reject_key] = _normalize_dialogue_line(value)
    if dialogue_entries:
        patches.append({
            "LogName": _log_name(npc_id, "Movie invitation dialogue", "movie:invites"),
            "Action": "EditData",
            "Target": f"Characters/Dialogue/{npc_id}",
            "Entries": dialogue_entries,
        })

    if model.spouse_invite_dialogue.strip():
        patches.append({
            "LogName": _log_name(npc_id, "Spouse movie invitation", "movie:invites"),
            "Action": "EditData",
            "Target": "Strings/Characters",
            "Entries": {
                f"MovieInvite_Spouse_{npc_id}": _normalize_dialogue_line(model.spouse_invite_dialogue),
            },
        })

    return patches


__all__ = [
    "ACTIVE_FESTIVAL_BY_ID",
    "ACTIVE_FESTIVAL_DEFS",
    "BUNDLED_MOVIE_CATALOG",
    "CONCESSION_TAGS",
    "ConcessionTastes",
    "MOVIE_GENRE_TAGS",
    "MOVIE_REJECT_DIALOGUE_KEYS",
    "MOVIE_RESPONSES",
    "MOVIE_RESPONSE_POINTS",
    "MOVIE_TIER_FALLBACK_TAGS",
    "MovieCatalog",
    "MovieReactionEntry",
    "MovieReactionRule",
    "MovieResponse",
    "MovieResponseBeat",
    "MovieResponseLine",
    "MovieSpecialResponses",
    "MovieTastes",
    "MovieValidationError",
    "MoviesCatalog",
    "PASSIVE_FESTIVAL_BY_ID",
    "PASSIVE_FESTIVAL_DEFS",
    "VANILLA_CONCESSIONS",
    "VANILLA_CONCESSION_BY_ID",
    "VANILLA_CONCESSION_BY_NAME",
    "VANILLA_CONCESSION_TAGS",
    "VANILLA_MOVIES",
    "VANILLA_MOVIE_BY_ID",
    "VANILLA_MOVIE_GENRE_TAGS",
    "VANILLA_MOVIE_RESPONSE_POINTS",
    "VanillaConcessionDef",
    "VanillaMovieDef",
    "compile_concession_tastes_entry",
    "compile_movie_patches",
    "compile_movies_reactions_entry",
    "load_movie_catalog",
    "load_movies_catalog",
    "movies_issues",
    "movies_structure_issues",
    "parse_movie_tastes",
    "serialize_movie_tastes",
    "validate_movie_tastes",
]
