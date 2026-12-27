#!/usr/bin/env python3
"""Deterministic 10-gate Stardew Valley 1.6.15 full-mod export verifier.

Pure Python, zero Qt dependencies. Verifies any exported MEETC#TE Content
Patcher 2.9+ ``[CP] *.zip`` archive, a project directory (``--project``), or
a built-in comprehensive synthetic character ``Maren`` (``--synthetic``) that
exercises every supported MEETC#TE Track 1/2/3 feature.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
import io
import json
from pathlib import Path
import re
import sys
import tempfile
from typing import Any
import zipfile

from PIL import Image, UnidentifiedImageError

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from meetcute_core.anchors import (
    ANCHOR_SCHEMES,
    extract_log_name_anchor,
    parse_studio_anchor,
)
from meetcute_core.artwork import portrait_scale, sprite_dimensions_valid
from meetcute_core.custom_items import (
    ATLAS_ASSET_PATH,
    CustomItem,
    CustomItemBuffs,
    CustomRecipe,
    serialize_custom_items,
    serialize_custom_recipes,
)
from meetcute_core.event_assets import (
    AnimationClip,
    CutsceneMap,
    EventAssetPack,
    EventOutfit,
    FrameStep,
    PropAsset,
    serialize_event_assets,
)
from meetcute_core.exporting import build_mod_archive, validate_character
from meetcute_core.game_scene_assets import content_root
from meetcute_core.installation import _compare_semver, _parse_semver
from meetcute_core.interior_furniture import validate_definition
from meetcute_core.interiors import InteriorDraft, import_atlas, new_interior
from meetcute_core.life import new_life_record, normalize_life
from meetcute_core.mail_quests import (
    MAIL_BACKGROUNDS,
    MAIL_TEXT_COLORS,
    REACTION_REQUIRED_QUEST_TYPES,
    VALID_QUEST_TYPES,
    MailAttachment,
    MailLetter,
    MailTrigger,
    StoryQuest,
    serialize_mail_letters,
    serialize_story_quests,
)
from meetcute_core.map_geometry import MapGeometryError, resolve_map_geometry
from meetcute_core.movies_festivals import (
    MOVIE_TIER_FALLBACK_TAGS,
    ConcessionTastes,
    MovieReactionRule,
    MovieResponseLine,
    MovieSpecialResponses,
    MovieTastes,
    serialize_movie_tastes,
)
from meetcute_core.projects import load_project, new_project, resolve_artwork, save_project
from meetcute_core.routine import (
    ACTIVE_FESTIVAL_BY_ID,
    ActiveFestivalEntry,
    DesertVendorShopItem,
    FestivalSpot,
    FestivalStagingAction,
    FestivalYearPlan,
    RoutinePack,
    ScheduleRule,
    ScheduleStop,
    SpecialDaysPlan,
    serialize_routine,
)
from meetcute_core.routine_compiler import (
    FLOWER_DANCE_WARP_FARMERS_TILES,
    is_reserved_festival_entry_key,
)
from meetcute_core.routine_sim import WINTER_STAR_CUTSCENE_WALKWAY
from meetcute_core.smapi_log_parser import parse_smapi_log_for_mod
from meetcute_core.spouse_patio import new_patio
from meetcute_core.story import (
    ActorPlacement,
    AmbientMood,
    Beat,
    BranchOption,
    CameraStart,
    ChoiceAnchor,
    ChoiceBranch,
    DialogueAnchor,
    EndBehavior,
    EventAftermath,
    EventTrigger,
    ItemGrant,
    MapRef,
    OutfitAction,
    PropAction,
    SceneCut,
    SceneTransition,
    SpriteAction,
    StoryEvent,
    serialize_event,
)
from meetcute_core.vanilla_routine import _cached_festival_data, load_festival_crowd
from meetcute_core.world import exported_location_id, new_location, new_world


DEFAULT_GAME_ROOT = Path(
    "/Volumes/Just for Fun/SteamLibrary/steamapps/common/Stardew Valley/Contents"
)

_MIN_CP_FORMAT = _parse_semver("2.9.0")
_MIN_SMAPI_VERSION = _parse_semver("4.0.0")
_VALID_TRIGGERS = frozenset({"DayStarted", "DayEnding", "LocationChanged", "Manual"})
_VALID_MAIL_TYPES = frozenset({"Now", "Tomorrow", "Received", "All"})
_MAIL_ITEM_CMD_RE = re.compile(r"%item\s+(.*?)\s*%%")
_LETTERBG_RE = re.compile(r"\[letterbg\s+([^\]]+)\]", re.IGNORECASE)
_TEXTCOLOR_RE = re.compile(r"\[textcolor\s+([^\]]+)\]", re.IGNORECASE)
_SCHEDULE_PREFIX_TOKENS = frozenset({"GOTO", "MAIL", "NOT"})

_SYNTHETIC_CUTSCENE_TMX = b"""<?xml version="1.0" encoding="UTF-8"?>
<map version="1.10" orientation="orthogonal" renderorder="right-down" width="12" height="10" tilewidth="16" tileheight="16" infinite="0">
 <properties>
  <property name="Outdoors" value="T"/>
 </properties>
 <layer id="1" name="Back" width="12" height="10"><data encoding="csv">
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0
</data></layer>
 <layer id="2" name="Buildings" width="12" height="10"><data encoding="csv">
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0
</data></layer>
 <layer id="3" name="Front" width="12" height="10"><data encoding="csv">
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0,
0,0,0,0,0,0,0,0,0,0,0,0
</data></layer>
</map>
"""


@dataclass(frozen=True)
class GateResult:
    gate: int
    name: str
    passed: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    details: str = ""


@dataclass(frozen=True)
class VerificationReport:
    passed: bool
    gates: tuple[GateResult, ...]
    total_errors: int
    total_warnings: int
    live_game_root_used: bool
    mod_id: str = ""
    npc_id: str = ""
    patch_count: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "total_errors": self.total_errors,
            "total_warnings": self.total_warnings,
            "live_game_root_used": self.live_game_root_used,
            "mod_id": self.mod_id,
            "npc_id": self.npc_id,
            "patch_count": self.patch_count,
            "gates": [asdict(g) for g in self.gates],
        }


def _resolve_live_game_root(game_root: str | Path | None) -> Path | None:
    if game_root is None:
        return None
    candidate = Path(game_root).expanduser()
    if not candidate.exists():
        return None
    try:
        content_root(candidate)
    except Exception:
        return None
    return candidate


def _save_png(path: Path, size: tuple[int, int], color: tuple[int, int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, color).save(path, format="PNG")


def build_synthetic_full_project(root: Path) -> dict[str, Any]:
    """Create a complete synthetic project ``Maren`` exercising EVERY MEETC#TE feature.

    Covers:
    - HD portraits (2x = 256x384), seasonal (winter) & beach outfits, romanceable sprite (64x480)
    - Custom residence interior + custom spouse room + custom spouse patio
    - v2 RoutinePack with schedules, animation clips, 4 active festivals (incl. spring24 Flower
      Dance in auto mode, winter8 Main-Event, winter25 safe spot), and Desert Festival vendor
    - 2 v2 Heart Events exercising AnimationClip, EventOutfit, PropAsset, CutsceneMap, and item grant
    - Movies & Concessions (specific movie + genre + wildcard + fallback tiers + ResponsePoint + reject)
    - 5 Mail Letters (item, cooking_recipe w/ spaces, crafting_recipe w/ underscore, quest, money)
    - 2 Story Quests (ItemDelivery 10-field + Location 9-field)
    - 3 Custom 16x16 Signature Items + Cooking & Crafting Recipes + gift taste overrides
    - FriendsAndFamily social circle (friend + custom relation + farmer non-exported arc)
    """
    project_root = Path(root) / "maren_project"
    project_root.mkdir(parents=True, exist_ok=True)

    # 1. Default HD portraits (2x: 256x384 -> 128x128 per expression, 6 frames) & 64x480 romance sprite
    portrait_rel = "artwork/originals/maren_portrait_hd.png"
    sprite_rel = "artwork/originals/maren_sprite.png"
    winter_portrait_rel = "artwork/originals/maren_winter_portrait.png"
    winter_sprite_rel = "artwork/originals/maren_winter_sprite.png"
    beach_portrait_rel = "artwork/originals/maren_beach_portrait.png"
    beach_sprite_rel = "artwork/originals/maren_beach_sprite.png"

    _save_png(project_root / portrait_rel, (256, 384), (170, 120, 150, 255))
    _save_png(project_root / sprite_rel, (64, 480), (110, 150, 180, 255))
    _save_png(project_root / winter_portrait_rel, (256, 384), (120, 145, 200, 255))
    _save_png(project_root / winter_sprite_rel, (64, 480), (100, 130, 195, 255))
    _save_png(project_root / beach_portrait_rel, (128, 192), (220, 175, 110, 255))
    _save_png(project_root / beach_sprite_rel, (64, 128), (210, 165, 95, 255))

    # 2. Custom 16x16 signature item sprites
    tea_rel = "custom_items/frost_tea.png"
    charm_rel = "custom_items/lantern_charm.png"
    clover_rel = "custom_items/pressed_clover.png"
    _save_png(project_root / tea_rel, (16, 16), (95, 190, 175, 255))
    _save_png(project_root / charm_rel, (16, 16), (235, 195, 90, 255))
    _save_png(project_root / clover_rel, (16, 16), (90, 175, 105, 255))

    custom_items = (
        CustomItem(
            id="ci-frost-tea",
            slug="frost_tea",
            display_name="Herbal Frost Tea",
            description="Steeped with winter mint and mountain pine needles.",
            category=-7,
            item_type="Cooking",
            price=180,
            edibility=24,
            is_drink=True,
            buffs=(
                CustomItemBuffs(
                    id="Drink",
                    duration=360,
                    attributes=(("Speed", 1.0), ("LuckLevel", 1.0)),
                ),
            ),
            context_tags=("tea_item", "color_cyan"),
            sprite_ref=tea_rel,
            placeholder=False,
            gift_taste="love",
        ),
        CustomItem(
            id="ci-lantern-charm",
            slug="lantern_charm",
            display_name="Lantern Charm",
            description="A small brass charm that glows softly at dusk.",
            category=-26,
            item_type="Crafting",
            price=250,
            edibility=-300,
            is_drink=False,
            context_tags=("keepsake_item",),
            sprite_ref=charm_rel,
            placeholder=False,
            gift_taste="like",
        ),
        CustomItem(
            id="ci-pressed-clover",
            slug="pressed_clover",
            display_name="Pressed Clover",
            description="A four-leaf valley clover preserved between linen pages.",
            category=-80,
            item_type="Basic",
            price=120,
            edibility=-300,
            is_drink=False,
            context_tags=("flower_item",),
            sprite_ref=clover_rel,
            placeholder=False,
            gift_taste="",
        ),
    )

    custom_recipes = (
        CustomRecipe(
            id="cr-frost-tea",
            item_id="ci-frost-tea",
            recipe_kind="cooking",
            display_name="Herbal Frost Tea",
            ingredients=(("815", 1), ("418", 1)),
            yield_count=1,
            unlock_mode="mail",
        ),
        CustomRecipe(
            id="cr-lantern-charm",
            item_id="ci-lantern-charm",
            recipe_kind="crafting",
            display_name="Lantern Charm",
            ingredients=(("335", 1), ("338", 2)),
            yield_count=1,
            unlock_mode="mail",
            station="Home",
        ),
    )

    # 3. Custom Home Interior + Custom Spouse Room + Custom Spouse Patio
    atlas_src = project_root / "_tmp_atlas.png"
    _save_png(atlas_src, (64, 16), (145, 130, 115, 255))
    imported_atlas = import_atlas(atlas_src, project_root)
    atlas_src.unlink(missing_ok=True)

    residence_interior = new_interior("residence")
    residence_interior["atlas"] = imported_atlas
    residence_interior["style"].update(floor=0, wall_top=1, wall_middle=2, wall_bottom=3)
    residence_interior["catalog"] = [
        validate_definition({
            "id": "(F)Maren.Rug",
            "name": "Woven Rug",
            "kind": "rug",
            "footprint": [3, 3],
            "sprite_size": [3, 3],
            "rotations": 1,
        }),
        validate_definition({
            "id": "(F)Maren.Table",
            "name": "Botanical Table",
            "kind": "table",
            "footprint": [1, 1],
            "sprite_size": [1, 1],
            "rotations": 1,
        }),
    ]
    res_draft = InteriorDraft(residence_interior)
    res_draft.place_furniture("(F)Maren.Rug", 5, 6)
    res_draft.place_furniture("(F)Maren.Table", 9, 6)

    cottage = new_location()
    cottage.update(
        id="loc-maren-cottage",
        name="Maren's Cottage",
        internal_name="MarenCottage",
        map=None,
        interior=res_draft.data,
        entry_x=res_draft.data["entry"][0],
        entry_y=res_draft.data["entry"][1],
        exit_x=res_draft.data["entry"][0],
        exit_y=res_draft.data["entry"][1] + 1,
        entrance={"map": "Town", "x": 34, "y": 62, "arrival_x": 34, "arrival_y": 63},
    )

    spouse_interior = new_interior("spouse")
    spouse_interior["atlas"] = imported_atlas
    spouse_interior["style"].update(floor=0, wall_top=1, wall_middle=2, wall_bottom=3)
    spouse_room = new_location()
    spouse_room.update(
        id="loc-maren-spouse",
        name="Maren's Study",
        internal_name="MarenStudy",
        spouse_room=True,
        map=None,
        interior=spouse_interior,
    )

    patio = new_patio()
    patio["sheets"]["spring_outdoorsTileSheet"] = {
        "source": "game",
        "image": "spring_outdoorsTileSheet",
        "columns": 4,
        "rows": 4,
    }
    patio["layers"]["Back"] = [["spring_outdoorsTileSheet", 0]] * 16

    world = {
        **new_world(),
        "locations": [cottage, spouse_room],
        "spouse_patio": patio,
    }

    # 4. Event Assets: clips, outfit (sprite + portrait), prop, cutscene_map
    outfit_sprite_rel = "event_assets/outfits/festival_coat_sprite.png"
    outfit_portrait_rel = "event_assets/outfits/festival_coat_portrait.png"
    prop_rel = "event_assets/props/lantern_prop.png"
    cutscene_map_rel = "event_assets/maps/maren_cove.tmx"

    _save_png(project_root / outfit_sprite_rel, (64, 128), (130, 175, 165, 255))
    _save_png(project_root / outfit_portrait_rel, (128, 192), (130, 175, 165, 255))
    _save_png(project_root / prop_rel, (16, 16), (245, 210, 95, 255))
    (project_root / cutscene_map_rel).parent.mkdir(parents=True, exist_ok=True)
    (project_root / cutscene_map_rel).write_bytes(_SYNTHETIC_CUTSCENE_TMX)

    clip_sketch = AnimationClip(
        id="clip-sketch",
        name="Field Sketch",
        intro_steps=(FrameStep(16, 1),),
        steps=(FrameStep(16, 2), FrameStep(17, 2)),
        outro_steps=(FrameStep(16, 1),),
        frame_ms=180,
        mode="loop",
        schedule_animation_key="maren_sketch",
        schedule_dialogue_mode="line",
        schedule_dialogue_text="Sketching the morning light!$h",
    )
    clip_sleep = AnimationClip(
        id="clip-sleep",
        name="Sleep",
        intro_steps=(FrameStep(32, 1),),
        steps=(FrameStep(32, 1),),
        outro_steps=(FrameStep(32, 1),),
        schedule_animation_key="maren_sleep",
        schedule_dialogue_mode="silent",
        laying_down=True,
    )
    event_outfit = EventOutfit(
        id="outfit-coat",
        name="Lantern Coat",
        suffix="LanternCoat",
        sprite_ref=outfit_sprite_rel,
        portrait_ref=outfit_portrait_rel,
    )
    event_prop = PropAsset(
        id="prop-lantern",
        slug="maren_lantern",
        name="Warm Lantern",
        texture_ref=prop_rel,
        frame_width=16,
        frame_height=16,
        frame_count=1,
        scale=1,
    )
    cutscene_map = CutsceneMap(
        id="cmap-cove",
        slug="maren_cove",
        name="Lantern Cove",
        tmx_ref=cutscene_map_rel,
        is_outdoors=True,
    )
    event_assets = EventAssetPack(
        clips=(clip_sketch, clip_sleep),
        outfits=(event_outfit,),
        props=(event_prop,),
        cutscene_maps=(cutscene_map,),
    )

    # 5. Character document with identity, dialogues, gifts, social circle, movies, mail, quests, v2 routine, v2 events
    doc = new_project()
    char = doc["character"]
    char.update(
        id="synthetic-maren-0001",
        name="Maren",
        internal_name="Maren",
        tagline="Botanist and lantern-maker of Pelican Town.",
        pronouns="she/her",
        gender="Female",
        occupation="Botanical Illustrator",
        bio="Maren presses valley herbs and crafts brass lanterns by the river.",
        age="adult",
        romanceable=True,
        season="fall",
        day=8,
        manners="polite",
        social_anxiety="neutral",
        optimism="positive",
        home_map="Town",
        home_x=32,
        home_y=62,
        kiss_sprite_index=28,
        kiss_sprite_facing_right=True,
        island_visits=True,
    )
    char["dialogues"] = [
        {"id": "dlg-intro", "trigger": "Introduction", "text": "Hello, @! I'm Maren. Lovely morning to press leaves.$h"},
        {"id": "dlg-mon", "trigger": "Mon", "text": "Monday mornings smell like cedar and rain."},
        {"id": "dlg-tue", "trigger": "Tue", "text": "I picked fresh mint near the river today.$h"},
        {"id": "dlg-wed", "trigger": "Wed", "text": "Have you tried steeping herbs with honey?"},
        {"id": "dlg-thu", "trigger": "Thu", "text": "The square looks peaceful at this hour."},
        {"id": "dlg-fri", "trigger": "Fri", "text": "Friday evenings are for tea and warm lamps.$h"},
        {"id": "dlg-sat", "trigger": "Sat", "text": "I like walking down to the beach on weekends."},
        {"id": "dlg-sun", "trigger": "Sun", "text": "A quiet Sunday is the best gift in the valley."},
        {
            "id": "dlg-bday",
            "trigger": "AcceptBirthdayGift_Loved",
            "text": "You remembered my birthday, @! Thank you!$l",
            "alternatives": ["Another wonderful birthday surprise! You're too kind.$h"],
        },
        {
            "id": "dlg-gift-tea",
            "trigger": "AcceptGift_(O){{ModId}}_frost_tea",
            "text": "You brewed Herbal Frost Tea for me?! The mint aroma is wonderful, @!$l",
        },
    ]
    char["gifts"] = {
        "love": ["(O)421", "(O)66", "(O){{ModId}}_pressed_clover"],
        "like": ["(O)395", "(O)614"],
        "neutral": ["(O)18"],
        "dislike": ["(O)330"],
        "hate": ["(O)168"],
        "reactions": {
            "love": "Oh! You found my favorite thing, @!$l",
            "like": "That's so thoughtful of you.$h",
            "neutral": "Thank you for bringing this by.",
            "dislike": "Oh... thank you, though I don't use this much.",
            "hate": "I'd really rather not keep this, sorry.$s",
        },
    }
    char["engagement_dialogue"] = [
        "I can't stop smiling since you asked, @.$l",
        "I'm already sketching plans for our porch lanterns!$h",
    ]

    # Social circle (FriendsAndFamily + non-exported farmer arc)
    char["relationships"] = [
        {
            "id": "rel-leah",
            "name": "Leah",
            "relation": "Friend",
            "game_relation": "",
            "export_to_game": True,
            "description": "Fellow artist who shares river walks.",
        },
        {
            "id": "rel-elliott",
            "name": "Elliott",
            "relation": "Colleague",
            "game_relation": "colleague",
            "export_to_game": True,
            "description": "Exchanges poems and botanical drawings.",
        },
        {
            "id": "rel-robin",
            "name": "Robin",
            "relation": "Mentor",
            "game_relation": "mentor",
            "export_to_game": True,
            "description": "Taught Maren brasswork and joinery.",
        },
        {
            "id": "rel-farmer-arc",
            "name": "Lantern Season",
            "relation": "Farmer bond",
            "game_relation": "",
            "export_to_game": False,
            "description": "Shared seasonal story arc with the farmer.",
            "story": {"stage": "outline", "target": "farmer", "kind": "relationship"},
        },
    ]

    # Movies & Concessions (intentionally put fallback rows before specific movies to prove compiler sorting)
    movies = MovieTastes(
        invite_dialogue="A movie together? Let's go, @!$h",
        spouse_invite_dialogue="Movie night with my favorite person! Lead the way.$l",
        reject_movie_dialogue="That film looks a little loud for my taste, @.$s",
        reactions=(
            MovieReactionRule(
                id="rx-fallback-love",
                tag="love",
                response="like",
                special_responses=MovieSpecialResponses(
                    before_movie=MovieResponseLine(text="I've been looking forward to this one!$h"),
                    after_movie=MovieResponseLine(text="That was genuinely lovely.$h"),
                ),
            ),
            MovieReactionRule(
                id="rx-fallback-like",
                tag="like",
                response="like",
                special_responses=MovieSpecialResponses(
                    before_movie=MovieResponseLine(text="Let's see how this turns out."),
                    after_movie=MovieResponseLine(text="A pleasant way to spend the evening."),
                ),
            ),
            MovieReactionRule(
                id="rx-fallback-dislike",
                tag="dislike",
                response="like",
                special_responses=MovieSpecialResponses(
                    before_movie=MovieResponseLine(text="I'm not sure about this one, @."),
                    after_movie=MovieResponseLine(text="Well, at least the popcorn was warm.$s"),
                ),
            ),
            MovieReactionRule(
                id="rx-genre-horror",
                tag="horror",
                response="like",
            ),
            MovieReactionRule(
                id="rx-mysterium",
                tag="fall_movie_0",
                response="love",
                special_responses=MovieSpecialResponses(
                    before_movie=MovieResponseLine(text="Mysterium! The lighting design is famous.$h"),
                    during_movie=MovieResponseLine(
                        text="Look at that shadow work!$h",
                        script="/emote $npc 20",
                        response_point="mysterium_shadow",
                    ),
                    after_movie=MovieResponseLine(text="I want to sketch half those scenes from memory!$h"),
                ),
            ),
            MovieReactionRule(
                id="rx-express",
                tag="winter_movie_1",
                response="love",
            ),
            MovieReactionRule(
                id="rx-prairie-reject",
                tag="summer_movie_0",
                response="reject",
            ),
        ),
        concessions=ConcessionTastes(
            loved=("Jasmine Tea", "Truffle Popcorn"),
            liked=("Gourmet", "Hot"),
            disliked=("Joja",),
        ),
    )
    char["movies"] = serialize_movie_tastes(movies)

    # 2 v2 Heart Events (clip + prop + outfit + cutscene_map + custom item aftermath)
    ev1 = StoryEvent(
        id="ev-maren-2h",
        name="Tea in the Square",
        game_event_slug="maren_2h_tea",
        status="ready",
        trigger_location="Town",
        trigger=EventTrigger(min_hearts=2, time_start=900, time_end=1800),
        scenes=(
            SceneCut(
                id="cut-town",
                name="Town Square",
                map_ref=MapRef(kind="vanilla", target_id="Town"),
                transition_in=SceneTransition(kind="black_reveal"),
                music="continue",
                camera_start=CameraStart(mode="actor", x=32, y=62, actor="$npc"),
                ambient_mood=AmbientMood(lighting_mode="natural"),
                actors=(
                    ActorPlacement(id="a-npc", actor_id="$npc", x=32, y=62, facing=2),
                    ActorPlacement(id="a-farmer", actor_id="farmer", x=32, y=64, facing=0),
                ),
                beats=(
                    Beat(
                        id="b-clip-prop",
                        cues=(
                            SpriteAction(id="sp1", mode="animate", actor="$npc", clip_id="clip-sketch"),
                            PropAction(id="pr1", mode="spawn_prop", instance_id="lnt1", prop_asset_id="prop-lantern", x=33, y=62),
                        ),
                        anchor=DialogueAnchor(actor="$npc", text="Oh, @! Try a sip of my new herbal tea.$h"),
                    ),
                    Beat(
                        id="b-choice",
                        cues=(SpriteAction(id="sp2", mode="stop", actor="$npc"),),
                        anchor=ChoiceAnchor(
                            mode="branch",
                            prompt="How does it taste?",
                            question_key="maren_tea_q",
                            branch_options=(
                                BranchOption(id="opt-warm", label="Warm and bright!", branch_id="br-warm"),
                                BranchOption(id="opt-herbal", label="Very earthy.", branch_id="br-herbal"),
                            ),
                        ),
                    ),
                ),
            ),
        ),
        branches={
            "br-warm": ChoiceBranch(
                id="br-warm",
                name="Warm reply",
                segments=(Beat(id="bw1", anchor=DialogueAnchor(actor="$npc", text="I'm so glad! Take a cup with you.$h")),),
            ),
            "br-herbal": ChoiceBranch(
                id="br-herbal",
                name="Herbal reply",
                segments=(Beat(id="bh1", anchor=DialogueAnchor(actor="$npc", text="That's the pine needles! Here, try another cup later.")),),
            ),
        },
        aftermath=EventAftermath(
            items=(ItemGrant(item_id="(O){{ModId}}_frost_tea", count=1),),
        ),
    )

    ev2 = StoryEvent(
        id="ev-maren-6h",
        name="Lantern Cove",
        game_event_slug="maren_6h_cove",
        status="ready",
        trigger_location="Beach",
        trigger=EventTrigger(min_hearts=6, time_start=1700, time_end=2200),
        scenes=(
            SceneCut(
                id="cut-beach",
                name="By the Tide",
                map_ref=MapRef(kind="vanilla", target_id="Beach"),
                transition_in=SceneTransition(kind="black_reveal"),
                music="continue",
                camera_start=CameraStart(mode="actor", x=28, y=21, actor="$npc"),
                ambient_mood=AmbientMood(lighting_mode="sunset"),
                actors=(
                    ActorPlacement(id="b-npc", actor_id="$npc", x=28, y=21, facing=2),
                    ActorPlacement(id="b-farmer", actor_id="farmer", x=26, y=21, facing=1),
                ),
                beats=(
                    Beat(
                        id="b-outfit",
                        cues=(OutfitAction(id="of1", actor="$npc", outfit_id="outfit-coat"),),
                        anchor=DialogueAnchor(actor="$npc", text="Come see the little cove where I test my lanterns.$h"),
                    ),
                ),
            ),
            SceneCut(
                id="cut-cove",
                name="Lantern Cove",
                map_ref=MapRef(kind="cutscene_map", target_id="cmap-cove"),
                transition_in=SceneTransition(kind="black_reveal"),
                music="continue",
                camera_start=CameraStart(mode="tile", x=6, y=5),
                ambient_mood=AmbientMood(lighting_mode="night"),
                actors=(
                    ActorPlacement(id="c-npc", actor_id="$npc", x=5, y=5, facing=1, outfit_id="outfit-coat"),
                    ActorPlacement(id="c-farmer", actor_id="farmer", x=7, y=5, facing=3),
                ),
                beats=(
                    Beat(
                        id="b-cove-talk",
                        anchor=DialogueAnchor(actor="$npc", text="Everything looks calmer by lantern light, doesn't it?$l"),
                    ),
                ),
            ),
        ),
        end_behavior=EndBehavior(kind="position", x=28, y=21, return_location="Beach"),
    )

    char["events"] = [serialize_event(ev1), serialize_event(ev2)]

    # 2 Quests (10-field ItemDelivery + 9-field Location)
    quests = (
        StoryQuest(
            id="q-tea-delivery",
            slug="warm_cup",
            quest_type="ItemDelivery",
            title="A Warm Cup",
            description="Maren asked if you could bring her a freshly steeped Herbal Frost Tea.",
            objective="Bring Maren a cup of Herbal Frost Tea.",
            target_npc="$npc",
            target_item_id="custom:frost_tea",
            count=1,
            reaction_text="It's still steaming! Thank you so much, @.$h",
            money_reward=350,
            can_be_cancelled=True,
            start_mode="mail",
            enabled=True,
        ),
        StoryQuest(
            id="q-mountain-visit",
            slug="mountain_herbs",
            quest_type="Location",
            title="Mountain Herbs",
            description="Maren spotted wild mint near the Mountain lake.",
            objective="Visit the Mountain to see the herb patch.",
            target_location="Mountain",
            money_reward=200,
            can_be_cancelled=True,
            start_mode="trigger",
            trigger_hearts=5,
            enabled=True,
        ),
    )

    # 5 Mail Letters covering item, cooking_recipe, crafting_recipe, quest, and money
    letters = (
        MailLetter(
            id="m-welcome-tea",
            slug="welcome_tea",
            title="A Sample of Frost Tea",
            body="Dear {Farmer},\n\nI steeped an extra jar of tea this morning. Enjoy!\n\n-Maren",
            background=1,
            text_color="white",
            attachment=MailAttachment(kind="item", item_id="custom:frost_tea", count=1),
            trigger=MailTrigger(kind="hearts", hearts=2, send_same_day=False),
            enabled=True,
        ),
        MailLetter(
            id="m-tea-recipe",
            slug="tea_recipe",
            title="Maren's Tea Recipe",
            body="Dear {Farmer},\n\nHere is my Herbal Frost Tea recipe so you can brew it anytime.\n\n-Maren",
            background=0,
            text_color="black",
            attachment=MailAttachment(kind="cooking_recipe", recipe_name="Herbal Frost Tea"),
            trigger=MailTrigger(kind="hearts", hearts=4, send_same_day=True),
            enabled=True,
        ),
        MailLetter(
            id="m-charm-recipe",
            slug="charm_recipe",
            title="Lantern Charm Blueprint",
            body="Hello {Farmer},\n\nRobin helped me write down the Lantern Charm plans for you.\n\n-Maren",
            background=3,
            text_color="purple",
            attachment=MailAttachment(kind="crafting_recipe", recipe_name="Lantern Charm"),
            trigger=MailTrigger(kind="hearts", hearts=6, send_same_day=False),
            enabled=True,
        ),
        MailLetter(
            id="m-tea-quest",
            slug="tea_favor",
            title="A Small Tea Favor",
            body="Dear {my friend / my dear},\n\nCould you bring a fresh cup by the square?\n\n-Maren",
            background=2,
            text_color="white",
            attachment=MailAttachment(kind="quest", quest_id="q-tea-delivery"),
            trigger=MailTrigger(kind="event", event_id="ev-maren-2h", send_same_day=False),
            enabled=True,
        ),
        MailLetter(
            id="m-winter-note",
            slug="winter_bonus",
            title="Winter Lantern Stipend",
            body="Happy winter, {Farmer}!\n\nHere is a small thank-you for all the herbs you shared.\n\n-Maren",
            background=0,
            text_color="blue",
            attachment=MailAttachment(kind="money", money=500),
            trigger=MailTrigger(kind="season_day", season="winter", day=10, min_year=1),
            enabled=True,
        ),
    )

    char["custom_items"] = serialize_custom_items(custom_items)
    char["custom_recipes"] = serialize_custom_recipes(custom_recipes)
    char["mail"] = serialize_mail_letters(letters)
    char["quests"] = serialize_story_quests(quests)

    # v2 RoutinePack using live-verified walkable Stardew 1.6.15 tiles
    cottage_id = exported_location_id(cottage, char)
    rpack = RoutinePack(
        rules=(
            ScheduleRule(
                id="r-spring",
                name="Spring daily",
                trigger_kind="season",
                season="spring",
                stops=(
                    ScheduleStop(
                        id="st1",
                        time=800,
                        location="Town",
                        x=32,
                        y=62,
                        facing="down",
                        behavior_kind="animation",
                        animation_clip_id="clip-sketch",
                        animation_key="maren_sketch",
                        dialogue_text="Catching the morning light in the square!$h",
                    ),
                    ScheduleStop(id="st2", time=1300, location="Beach", x=28, y=21, facing="down"),
                    ScheduleStop(id="st3", time=1700, location="Forest", x=68, y=20, facing="right"),
                    ScheduleStop(
                        id="st4",
                        time=2130,
                        location=cottage_id,
                        x=6,
                        y=7,
                        facing="down",
                        behavior_kind="animation",
                        animation_clip_id="clip-sleep",
                        animation_key="maren_sleep",
                    ),
                ),
            ),
            ScheduleRule(
                id="r-rain",
                name="Rainy day",
                trigger_kind="rain",
                stops=(
                    ScheduleStop(id="sr1", time=900, location="Saloon", x=16, y=18, facing="up", dialogue_text="Rain makes the tea taste better."),
                    ScheduleStop(id="sr2", time=2100, stop_kind="bed", location="bed"),
                ),
            ),
            ScheduleRule(
                id="r-green",
                name="Green Rain Y1",
                trigger_kind="green_rain_y1",
                stops=(
                    ScheduleStop(id="sg1", time=0, time_mode="start_of_day", location="Saloon", x=14, y=18, facing="down"),
                ),
            ),
            ScheduleRule(
                id="r-desert1",
                name="Desert Festival Day 1",
                trigger_kind="passive_festival",
                passive_festival_id="DesertFestival",
                passive_festival_day=1,
                stops=(
                    ScheduleStop(id="sd1", time=900, location="Desert", x=26, y=26, facing="down"),
                ),
            ),
            ScheduleRule(
                id="r-mar-mon",
                name="Married Mondays",
                trigger_kind="marriage_weekday",
                weekday="Mon",
                stops=(
                    ScheduleStop(id="sm1", time=930, location="Town", x=30, y=62, facing="down"),
                    ScheduleStop(id="sm2", time=1800, stop_kind="bed", location="bed"),
                ),
            ),
        ),
        festivals={
            "spring13": ActiveFestivalEntry(
                festival_id="spring13",
                attends=True,
                year1=FestivalYearPlan(
                    setup=FestivalSpot(
                        x=32,
                        y=62,
                        facing="right",
                        staging=(FestivalStagingAction(id="fa1", kind="emote", emote_id=20),),
                    ),
                    main_event=FestivalSpot(
                        x=32,
                        y=62,
                        facing="down",
                        staging=(FestivalStagingAction(id="fa2", kind="jump", phase="main_event", post_event_key="afterEggHunt"),),
                    ),
                    dialogue="May the sharpest eyes win the egg hunt!$h",
                    spouse_dialogue="Let's hunt for eggs together, @!$l",
                ),
                year2_override=True,
                year2=FestivalYearPlan(
                    setup=FestivalSpot(x=32, y=62, facing="left"),
                    main_event=FestivalSpot(x=33, y=61, facing="down"),
                    dialogue="Year two egg hunt already!$h",
                ),
            ),
            "spring24": ActiveFestivalEntry(
                festival_id="spring24",
                attends=True,
                year1=FestivalYearPlan(
                    setup=FestivalSpot(x=15, y=25, facing="down"),
                    main_event=FestivalSpot(x=6, y=31, facing="up"),
                    dialogue="The wildflowers smell wonderful today.$h",
                ),
            ),
            "winter8": ActiveFestivalEntry(
                festival_id="winter8",
                attends=True,
                year1=FestivalYearPlan(
                    setup=FestivalSpot(x=68, y=20, facing="down"),
                    main_event=FestivalSpot(
                        x=68,
                        y=20,
                        facing="up",
                        staging=(FestivalStagingAction(id="fw1", kind="jump", phase="main_event", post_event_key="afterIceFishing"),),
                    ),
                    dialogue="Bundle up by the ice lake!$h",
                ),
            ),
            "winter25": ActiveFestivalEntry(
                festival_id="winter25",
                attends=True,
                year1=FestivalYearPlan(
                    setup=FestivalSpot(x=32, y=62, facing="down"),
                    dialogue="Happy Feast of the Winter Star, @!$h",
                ),
            ),
        },
        special_days=SpecialDaysPlan(
            # Leave flower_dance_can_dance=None (auto) & winter_star_participant="auto" to verify auto fix!
            flower_dance_can_dance=None,
            flower_dance_accept="I'd love to dance with you, @!$l",
            flower_dance_decline="Maybe next spring, @.",
            winter_star_participant="auto",
            winter_star_gifts=("(O)395", "(O)614"),
            winter_star_give_before="I made this especially for you!",
            winter_star_receive_gift="Oh, thank you so much!$h",
            green_rain_dialogue_y1="The whole valley turned emerald green!",
            green_rain_dialogue_y2="Green Rain again — at least my herbs love it.",
            patio_dialogue="The herbs on the patio love this morning sun, @.$h",
            can_visit_island="TRUE",
            resort_dialogues={
                "Resort": "The island sea breeze is perfect for sketching.$h",
                "Resort_Bar": "A cold drink by the water sounds wonderful.",
            },
            desert_vendor_enabled=True,
            desert_vendor_items=(DesertVendorShopItem(item_id="(O)395", price=15, stock=3),),
        ),
    )
    char["routine"] = serialize_routine(rpack)

    # Life conditional & spouse dialogue
    life = normalize_life()
    rain_line = new_life_record("dialogues", char)
    rain_line.update(enabled=True, name="Rainy day", text="Tea tastes richer when it rains.$h")
    rain_line["conditions"]["weather"] = "rainy"
    spouse_line = new_life_record("spouse_dialogue", char)
    spouse_line.update(enabled=True, name="Morning together", moment="morning", text="Good morning, love. Fresh tea is on the stove.$l")
    life["dialogues"].append(rain_line)
    life["spouse_dialogue"].append(spouse_line)
    char["life"] = life

    doc["artwork"] = {
        "portrait": portrait_rel,
        "sprite": sprite_rel,
        "variants": {
            "winter": {"portrait": winter_portrait_rel, "sprite": winter_sprite_rel},
            "beach": {"portrait": beach_portrait_rel, "sprite": beach_sprite_rel},
        },
    }
    doc["world"] = world
    doc["event_assets"] = serialize_event_assets(event_assets)

    project_file = save_project(doc, project_root / "character.json")
    return {
        "project_file": project_file,
        "project_root": project_root,
        "document": load_project(project_file),
    }


def _export_project_dir(project_dir: Path) -> bytes:
    project_file = project_dir if project_dir.is_file() else (project_dir / "character.json")
    doc = load_project(project_file)
    root = project_file.parent
    portrait = resolve_artwork(doc, project_file, "portrait")
    sprite = resolve_artwork(doc, project_file, "sprite")
    appearances: dict[str, dict[str, Path]] = {}
    for variant in ("spring", "summer", "fall", "winter", "beach"):
        sheets: dict[str, Path] = {}
        for kind in ("portrait", "sprite"):
            resolved = resolve_artwork(doc, project_file, kind, variant=variant)
            if resolved is not None:
                sheets[kind] = resolved
        if sheets:
            appearances[variant] = sheets
    return build_mod_archive(
        doc["character"],
        portrait,
        sprite,
        appearances=appearances or None,
        world=doc.get("world"),
        project_root=root,
        project_document=doc,
        event_assets=doc.get("event_assets"),
    )


def _extract_schedule_tile_checks(
    schedule_json: Mapping[str, Any],
    npc_home_map: str,
) -> list[tuple[str, str, int, int]]:
    """Parse ``assets/schedule.json`` strings into ``(schedule_key, location, x, y)`` tuples."""
    checks: list[tuple[str, str, int, int]] = []
    for sched_key, raw_val in schedule_json.items():
        if not isinstance(raw_val, str) or not raw_val.strip():
            continue
        if sched_key.endswith("_Replacement"):
            parts = raw_val.split()
            if len(parts) >= 3 and parts[1].lstrip("-").isdigit() and parts[2].lstrip("-").isdigit():
                checks.append((sched_key, parts[0], int(parts[1]), int(parts[2])))
            continue
        prev_loc = npc_home_map
        for segment in raw_val.split("/"):
            tokens = segment.strip().split()
            if not tokens or tokens[0].upper() in _SCHEDULE_PREFIX_TOKENS:
                continue
            if len(tokens) >= 2 and tokens[1].casefold() == "bed":
                continue
            # Segment form A: <time> <Map> <x> <y> [<facing> ...]
            if (
                len(tokens) >= 4
                and not tokens[1].lstrip("-").isdigit()
                and tokens[2].lstrip("-").isdigit()
                and tokens[3].lstrip("-").isdigit()
            ):
                loc = tokens[1]
                prev_loc = loc
                checks.append((sched_key, loc, int(tokens[2]), int(tokens[3])))
            # Segment form B (omitted map): <time> <x> <y> [<facing> ...]
            elif (
                len(tokens) >= 3
                and tokens[1].lstrip("-").isdigit()
                and tokens[2].lstrip("-").isdigit()
                and prev_loc
            ):
                checks.append((sched_key, prev_loc, int(tokens[1]), int(tokens[2])))
    return checks


def _parse_event_header_actors(script: str) -> list[tuple[str, int, int]]:
    """Extract ``(actor, x, y)`` tuples from a Stardew event header (field index 2)."""
    parts = script.split("/")
    if len(parts) < 3:
        return []
    tokens = parts[2].strip().split()
    actors: list[tuple[str, int, int]] = []
    idx = 0
    while idx + 3 < len(tokens):
        actor_name = tokens[idx]
        if tokens[idx + 1].lstrip("-").isdigit() and tokens[idx + 2].lstrip("-").isdigit():
            x, y = int(tokens[idx + 1]), int(tokens[idx + 2])
            if x >= 0 and y >= 0:
                actors.append((actor_name, x, y))
        idx += 4
    return actors


def verify_mod_archive(
    archive_source: bytes | str | Path,
    *,
    game_root: str | Path | None = DEFAULT_GAME_ROOT,
) -> VerificationReport:
    """Run all 10 Stardew Valley 1.6.15 verification gates on a mod ZIP archive."""
    live_root = _resolve_live_game_root(game_root)
    live_content_root = content_root(live_root) if live_root is not None else None
    gates: list[GateResult] = []

    raw_bytes = archive_source if isinstance(archive_source, bytes) else Path(archive_source).read_bytes()

    # Shared state parsed across gates
    root_prefix = ""
    manifest: dict[str, Any] = {}
    content: dict[str, Any] = {}
    changes: list[dict[str, Any]] = []
    dialogue_json: dict[str, Any] = {}
    schedule_json: dict[str, Any] = {}
    project_json: dict[str, Any] = {}
    validation_json: list[dict[str, Any]] = []
    readme_text = ""
    names: set[str] = set()
    mod_id = ""
    npc_id = ""
    npc_entry: dict[str, Any] = {}

    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        g1 = GateResult(1, "manifest_and_cp_schema", False, (f"Invalid ZIP archive: {exc}",))
        return VerificationReport(False, (g1,), 1, 0, live_root is not None)

    with zf_ctx as zf:
        names = set(zf.namelist())

        # === GATE 1: Archive & Manifest / CP 2.x Schema ===
        g1_errors: list[str] = []
        g1_warnings: list[str] = []
        top_dirs = {n.split("/", 1)[0] for n in names if "/" in n}
        if len(top_dirs) != 1:
            g1_errors.append(f"Expected exactly 1 root folder in ZIP, found {sorted(top_dirs)}.")
        else:
            folder = next(iter(top_dirs))
            if not folder.startswith("[CP] "):
                g1_errors.append(f"Root folder '{folder}' must start with '[CP] '.")
            root_prefix = folder + "/"

        def _read_json(rel: str, required: bool = True) -> Any:
            full = root_prefix + rel
            if full not in names:
                if required:
                    g1_errors.append(f"Missing required archive file '{rel}'.")
                return None
            try:
                return json.loads(zf.read(full).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                g1_errors.append(f"Invalid UTF-8 JSON in '{rel}': {exc}")
                return None

        manifest = _read_json("manifest.json") or {}
        content = _read_json("content.json") or {}
        dialogue_json = _read_json("assets/dialogue.json") or {}
        schedule_json = _read_json("assets/schedule.json") or {}
        project_json = _read_json("project.json") or {}
        validation_json = _read_json("validation.json", required=False) or []
        if (root_prefix + "README.txt") in names:
            readme_text = zf.read(root_prefix + "README.txt").decode("utf-8", errors="replace")

        if isinstance(manifest, dict) and manifest:
            mod_id = str(manifest.get("UniqueID") or "").strip()
            if not mod_id:
                g1_errors.append("manifest.json missing nonempty UniqueID.")
            cpf = manifest.get("ContentPackFor")
            if not isinstance(cpf, dict) or cpf.get("UniqueID") != "Pathoschild.ContentPatcher":
                g1_errors.append("manifest.json ContentPackFor.UniqueID must be 'Pathoschild.ContentPatcher'.")
            min_api = _parse_semver(str(manifest.get("MinimumApiVersion") or ""))
            if min_api is None or _compare_semver(min_api, _MIN_SMAPI_VERSION) < 0:
                g1_errors.append(f"MinimumApiVersion must be >= 4.0.0 (got {manifest.get('MinimumApiVersion')!r}).")

        if isinstance(content, dict) and content:
            cp_fmt = _parse_semver(str(content.get("Format") or ""))
            if cp_fmt is None or _compare_semver(cp_fmt, _MIN_CP_FORMAT) < 0:
                g1_errors.append(f"content.json Format must be >= 2.9.0 (got {content.get('Format')!r}).")
            raw_changes = content.get("Changes")
            if not isinstance(raw_changes, list):
                g1_errors.append("content.json Changes must be a list.")
            else:
                changes = [c for c in raw_changes if isinstance(c, dict)]

        has_festival_patches = any(
            str(p.get("Target") or "").startswith("Data/Festivals/") for p in changes
        )
        if has_festival_patches and "Festival participation is disabled." in readme_text:
            g1_errors.append("README.txt falsely states 'Festival participation is disabled.' while festival patches are exported.")

        gates.append(GateResult(
            1,
            "manifest_and_cp_schema",
            not g1_errors,
            tuple(g1_errors),
            tuple(g1_warnings),
            f"Format={content.get('Format')}, patches={len(changes)}, UniqueID={mod_id}",
        ))

        # Locate primary NPC entry from Data/Characters
        char_patch = next((p for p in changes if p.get("Target") == "Data/Characters" and isinstance(p.get("Entries"), dict)), None)
        if char_patch is not None and char_patch["Entries"]:
            npc_id, npc_entry = next(iter(char_patch["Entries"].items()))

        # === GATE 2: Asset Existence & PNG Dimension Integrity ===
        g2_errors: list[str] = []
        g2_warnings: list[str] = []
        checked_from_files = 0
        default_sprite_frames = 0
        for idx, patch in enumerate(changes):
            action = str(patch.get("Action") or "")
            from_file = patch.get("FromFile")
            if action in ("Load", "EditImage", "EditMap") and isinstance(from_file, str):
                checked_from_files += 1
                zip_member = root_prefix + from_file
                if zip_member not in names:
                    g2_errors.append(f"Patch #{idx} ({patch.get('Target')}) references missing FromFile '{from_file}'.")
                    continue
                if from_file.lower().endswith(".png"):
                    try:
                        with Image.open(io.BytesIO(zf.read(zip_member))) as im:
                            if im.format != "PNG":
                                g2_errors.append(f"'{from_file}' is not a valid PNG.")
                            elif getattr(im, "n_frames", 1) != 1:
                                g2_errors.append(f"'{from_file}' must be a static single-frame PNG.")
                            else:
                                w, h = im.size
                                target = str(patch.get("Target") or "")
                                if target == f"Portraits/{npc_id}" or (target.startswith(f"Portraits/{npc_id}_") and action == "Load"):
                                    if not portrait_scale(w, h):
                                        g2_errors.append(f"Portrait '{from_file}' has invalid dimensions {w}x{h}.")
                                elif target == f"Characters/{npc_id}":
                                    rom = bool(npc_entry.get("CanBeRomanced", False))
                                    if not sprite_dimensions_valid(w, h, rom):
                                        g2_errors.append(f"Sprite '{from_file}' has invalid dimensions {w}x{h} (romanceable={rom}).")
                                    default_sprite_frames = (h // 32) * 4
                    except (UnidentifiedImageError, OSError, ValueError) as exc:
                        g2_errors.append(f"Could not decode PNG '{from_file}': {exc}")

        # Verify custom item atlas assets/objects.png matches Data/Objects SpriteIndex
        objects_patches = [p for p in changes if p.get("Target") == "Data/Objects" and isinstance(p.get("Entries"), dict)]
        exported_objects: dict[str, dict[str, Any]] = {}
        for op in objects_patches:
            for k, v in op["Entries"].items():
                if isinstance(v, dict):
                    exported_objects[k] = v
        if exported_objects:
            atlas_member = root_prefix + ATLAS_ASSET_PATH
            if atlas_member not in names:
                g2_errors.append(f"Data/Objects exported {len(exported_objects)} items but '{ATLAS_ASSET_PATH}' is missing from ZIP.")
            else:
                try:
                    with Image.open(io.BytesIO(zf.read(atlas_member))) as atlas_im:
                        aw, ah = atlas_im.size
                        max_idx = max(int(v.get("SpriteIndex", 0)) for v in exported_objects.values())
                        expected_w = 16 * (max_idx + 1)
                        if ah != 16 or aw != expected_w or aw % 16 != 0:
                            g2_errors.append(
                                f"'{ATLAS_ASSET_PATH}' dimensions {aw}x{ah} do not match expected {expected_w}x16 for {max_idx + 1} items."
                            )
                        if atlas_im.mode != "RGBA":
                            g2_errors.append(f"'{ATLAS_ASSET_PATH}' must be RGBA (got {atlas_im.mode}).")
                except (UnidentifiedImageError, OSError, ValueError) as exc:
                    g2_errors.append(f"Could not decode '{ATLAS_ASSET_PATH}': {exc}")

        gates.append(GateResult(
            2,
            "assets_and_png_integrity",
            not g2_errors,
            tuple(g2_errors),
            tuple(g2_warnings),
            f"Checked {checked_from_files} FromFile refs, {len(exported_objects)} custom objects",
        ))

        # === GATE 3: List<T> EditData Keying, C# Id Casing & Reaction Ordering ===
        g3_errors: list[str] = []
        g3_warnings: list[str] = []
        movie_rx_count = 0
        concession_count = 0
        trigger_count = 0

        for patch in changes:
            target = str(patch.get("Target") or "")
            entries = patch.get("Entries")
            if not isinstance(entries, dict):
                continue
            if target == "Data/MoviesReactions":
                for k, v in entries.items():
                    movie_rx_count += 1
                    if not isinstance(v, dict):
                        g3_errors.append(f"Data/MoviesReactions entry '{k}' must be an object.")
                        continue
                    if v.get("NPCName") != k:
                        g3_errors.append(f"Data/MoviesReactions key '{k}' != NPCName '{v.get('NPCName')}' (breaks ListKeyValueEditor).")
                    reactions = v.get("Reactions")
                    if isinstance(reactions, list):
                        seen_fallback = False
                        seen_rx_ids: set[str] = set()
                        for r_idx, rx in enumerate(reactions):
                            if not isinstance(rx, dict):
                                g3_errors.append(f"Data/MoviesReactions[{k}].Reactions[{r_idx}] must be an object.")
                                continue
                            if "ID" in rx:
                                g3_errors.append(f"Data/MoviesReactions[{k}].Reactions[{r_idx}] uses 'ID' instead of C# 'Id'.")
                            rx_id = rx.get("Id")
                            if not isinstance(rx_id, str) or not rx_id.strip():
                                g3_errors.append(f"Data/MoviesReactions[{k}].Reactions[{r_idx}] missing nonempty 'Id'.")
                            elif rx_id in seen_rx_ids:
                                g3_errors.append(f"Duplicate MovieReaction Id '{rx_id}'.")
                            else:
                                seen_rx_ids.add(rx_id)
                            tag = str(rx.get("Tag") or "")
                            if tag in MOVIE_TIER_FALLBACK_TAGS:
                                seen_fallback = True
                                if rx.get("Response") != "like":
                                    g3_errors.append(
                                        f"Fallback MovieReaction tier '{tag}' must have Response='like' (got {rx.get('Response')!r})."
                                    )
                            elif seen_fallback:
                                g3_errors.append(
                                    f"Specific/genre MovieReaction '{tag}' appears AFTER a tier fallback row; Stardew evaluates first-match-wins."
                                )
            elif target == "Data/ConcessionTastes":
                for k, v in entries.items():
                    concession_count += 1
                    if not isinstance(v, dict) or v.get("Name") != k:
                        g3_errors.append(
                            f"Data/ConcessionTastes key '{k}' != Name '{v.get('Name') if isinstance(v, dict) else None}'."
                        )
            elif target == "Data/TriggerActions":
                for k, v in entries.items():
                    trigger_count += 1
                    if not isinstance(v, dict):
                        g3_errors.append(f"Data/TriggerActions entry '{k}' must be an object.")
                        continue
                    if "ID" in v:
                        g3_errors.append(f"Data/TriggerActions['{k}'] uses 'ID' instead of C# 'Id'.")
                    if v.get("Id") != k:
                        g3_errors.append(f"Data/TriggerActions key '{k}' != Id '{v.get('Id')}' (breaks ListKeyValueEditor).")
                    trig = str(v.get("Trigger") or "").strip()
                    trig_parts = trig.split()
                    if not trig_parts or any(tp not in _VALID_TRIGGERS for tp in trig_parts):
                        g3_errors.append(f"Data/TriggerActions['{k}'] has invalid Trigger '{trig}'.")
                    action_str = str(v.get("Action") or "").strip()
                    if action_str:
                        atok = action_str.split()
                        if atok[0] == "AddMail":
                            if len(atok) < 3:
                                g3_errors.append(f"Data/TriggerActions['{k}'] AddMail action malformed: '{action_str}'.")
                            elif len(atok) >= 4 and atok[3] not in _VALID_MAIL_TYPES:
                                g3_errors.append(f"Data/TriggerActions['{k}'] invalid MailType '{atok[3]}'.")
                            if trig == "DayStarted" and (len(atok) < 4 or atok[3] != "Now"):
                                g3_warnings.append(
                                    f"Data/TriggerActions['{k}'] uses DayStarted without 'Now' (delays delivery by one extra day)."
                                )

        gates.append(GateResult(
            3,
            "list_editdata_keying_and_ordering",
            not g3_errors,
            tuple(g3_errors),
            tuple(g3_warnings),
            f"MoviesReactions={movie_rx_count}, ConcessionTastes={concession_count}, TriggerActions={trigger_count}",
        ))

        # === GATE 4: Patch Dependency Order ===
        g4_errors: list[str] = []
        g4_warnings: list[str] = []

        def _first_idx(predicate) -> int | None:
            for i, p in enumerate(changes):
                if predicate(p):
                    return i
            return None

        idx_load_obj = _first_idx(lambda p: p.get("Action") == "Load" and str(p.get("Target") or "").endswith("/Objects"))
        idx_data_obj = _first_idx(lambda p: p.get("Target") == "Data/Objects")
        idx_cooking = _first_idx(lambda p: p.get("Target") == "Data/CookingRecipes")
        idx_crafting = _first_idx(lambda p: p.get("Target") == "Data/CraftingRecipes")
        idx_gifts = _first_idx(lambda p: p.get("Target") == "Data/NPCGiftTastes")
        idx_quests = _first_idx(lambda p: p.get("Target") == "Data/Quests")
        idx_mail = _first_idx(lambda p: p.get("Target") == "Data/mail")
        idx_triggers = _first_idx(lambda p: p.get("Target") == "Data/TriggerActions")
        idx_events = _first_idx(lambda p: p.get("Action") == "EditData" and str(p.get("Target") or "").startswith("Data/Events/"))

        if idx_data_obj is not None:
            if idx_load_obj is None or idx_load_obj > idx_data_obj:
                g4_errors.append("Load Mods/{{ModId}}/Objects must precede EditData Data/Objects.")
            for dep_name, dep_idx in (
                ("Data/CookingRecipes", idx_cooking),
                ("Data/CraftingRecipes", idx_crafting),
                ("Data/NPCGiftTastes", idx_gifts),
                ("Data/Quests", idx_quests),
                ("Data/mail", idx_mail),
                ("Data/Events/*", idx_events),
            ):
                if dep_idx is not None and idx_data_obj > dep_idx:
                    g4_errors.append(f"Data/Objects (patch #{idx_data_obj}) must precede {dep_name} (patch #{dep_idx}).")
        if idx_quests is not None and idx_mail is not None and idx_quests > idx_mail:
            g4_errors.append("Data/Quests must precede Data/mail.")
        if idx_quests is not None and idx_triggers is not None and idx_quests > idx_triggers:
            g4_errors.append("Data/Quests must precede Data/TriggerActions.")
        if idx_mail is not None and idx_triggers is not None and idx_mail > idx_triggers:
            g4_errors.append("Data/mail must precede Data/TriggerActions.")

        # Verify Load precedes EditData for custom NPC dialogue & MarriageDialogue assets
        for dlg_target in (f"Characters/Dialogue/{npc_id}", f"Characters/Dialogue/MarriageDialogue{npc_id}"):
            if not npc_id:
                continue
            idx_dlg_load = _first_idx(lambda p, t=dlg_target: p.get("Action") == "Load" and p.get("Target") == t)
            idx_dlg_edit = _first_idx(lambda p, t=dlg_target: p.get("Action") == "EditData" and p.get("Target") == t)
            if idx_dlg_edit is not None and (idx_dlg_load is None or idx_dlg_load > idx_dlg_edit):
                g4_errors.append(
                    f"Load {dlg_target} must precede EditData {dlg_target} (EditData at patch #{idx_dlg_edit})."
                )

        gates.append(GateResult(
            4,
            "patch_dependency_order",
            not g4_errors,
            tuple(g4_errors),
            tuple(g4_warnings),
            "Dependency ordering verified across Objects, Recipes, Gifts, Events, Quests, Mail, Triggers",
        ))

        # === GATE 5: Mailbox & Recipe Grammar ===
        g5_errors: list[str] = []
        g5_warnings: list[str] = []

        exported_cooking: dict[str, str] = {}
        exported_crafting: dict[str, str] = {}
        exported_mail: dict[str, str] = {}
        exported_quests: dict[str, str] = {}

        for p in changes:
            target = str(p.get("Target") or "")
            entries = p.get("Entries")
            if not isinstance(entries, dict):
                continue
            if target == "Data/CookingRecipes":
                exported_cooking.update({k: str(v) for k, v in entries.items()})
            elif target == "Data/CraftingRecipes":
                exported_crafting.update({k: str(v) for k, v in entries.items()})
            elif target == "Data/mail":
                exported_mail.update({k: str(v) for k, v in entries.items()})
            elif target == "Data/Quests":
                exported_quests.update({k: str(v) for k, v in entries.items()})

        for rkey, rval in exported_cooking.items():
            fields = rval.split("/")
            if len(fields) != 5:
                g5_errors.append(f"Data/CookingRecipes['{rkey}'] must have 5 '/' fields (got {len(fields)}).")
        for rkey, rval in exported_crafting.items():
            fields = rval.split("/")
            if len(fields) != 6:
                g5_errors.append(f"Data/CraftingRecipes['{rkey}'] must have 6 '/' fields (got {len(fields)}).")

        mail_delivered_cooking: set[str] = set()
        mail_delivered_crafting: set[str] = set()
        for mkey, mval in exported_mail.items():
            raw_item_count = len(re.findall(r"%item\b", mval, re.IGNORECASE))
            cmds = _MAIL_ITEM_CMD_RE.findall(mval)
            if raw_item_count != len(cmds):
                g5_errors.append(f"Data/mail['{mkey}'] has an unclosed '%item' command.")
            if len(cmds) > 1:
                g5_errors.append(f"Data/mail['{mkey}'] contains {len(cmds)} '%item' commands (Stardew allows at most 1).")

            for bg_arg in _LETTERBG_RE.findall(mval):
                bg_tokens = bg_arg.strip().split()
                if len(bg_tokens) == 1:
                    if not bg_tokens[0].isdigit() or int(bg_tokens[0]) not in MAIL_BACKGROUNDS:
                        g5_errors.append(f"Data/mail['{mkey}'] has invalid [letterbg {bg_arg}].")
                elif len(bg_tokens) == 2:
                    if not bg_tokens[1].isdigit() or int(bg_tokens[1]) < 0:
                        g5_errors.append(f"Data/mail['{mkey}'] has invalid custom [letterbg {bg_arg}].")
                else:
                    g5_errors.append(f"Data/mail['{mkey}'] has malformed [letterbg {bg_arg}].")

            for col_arg in _TEXTCOLOR_RE.findall(mval):
                if col_arg.strip() not in MAIL_TEXT_COLORS:
                    g5_errors.append(f"Data/mail['{mkey}'] uses unsupported [textcolor {col_arg}].")

            for cmd in cmds:
                parts = cmd.strip().split()
                if not parts:
                    g5_errors.append(f"Data/mail['{mkey}'] has empty '%item' command.")
                    continue
                kind = parts[0]
                if kind == "cookingRecipe":
                    rname = " ".join(parts[1:]).strip()
                    if not rname:
                        g5_errors.append(f"Data/mail['{mkey}'] cookingRecipe attachment missing recipe name.")
                    elif exported_cooking and rname not in exported_cooking:
                        g5_errors.append(
                            f"Data/mail['{mkey}'] references cookingRecipe '{rname}' not in Data/CookingRecipes "
                            f"(keys: {sorted(exported_cooking)}; cookingRecipe keeps spaces, never underscores!)."
                        )
                    else:
                        mail_delivered_cooking.add(rname)
                elif kind == "craftingRecipe":
                    if len(parts) != 2:
                        g5_errors.append(
                            f"Data/mail['{mkey}'] craftingRecipe must be a single underscore-joined token (got '{' '.join(parts[1:])}')."
                        )
                    else:
                        tok = parts[1]
                        matched_key = (
                            tok if tok in exported_crafting
                            else (tok.replace("_", " ") if tok.replace("_", " ") in exported_crafting else None)
                        )
                        if exported_crafting and matched_key is None:
                            g5_errors.append(
                                f"Data/mail['{mkey}'] references craftingRecipe '{tok}' not in Data/CraftingRecipes "
                                f"(keys: {sorted(exported_crafting)})."
                            )
                        elif matched_key is not None:
                            mail_delivered_crafting.add(matched_key)
                elif kind == "id":
                    if len(parts) < 3:
                        g5_errors.append(f"Data/mail['{mkey}'] '%item id' missing item or count.")
                    else:
                        item_tok = parts[1]
                        if item_tok.startswith("(O){{ModId}}_"):
                            unqual = item_tok[3:]
                            if unqual not in exported_objects:
                                g5_errors.append(f"Data/mail['{mkey}'] references unknown custom object '{item_tok}'.")
                elif kind == "quest":
                    if len(parts) < 2:
                        g5_errors.append(f"Data/mail['{mkey}'] '%item quest' missing quest ID.")
                    else:
                        qtok = parts[1]
                        if qtok.startswith("{{ModId}}_") and qtok not in exported_quests:
                            g5_errors.append(f"Data/mail['{mkey}'] references unknown quest '{qtok}'.")

        # Auto-mail trap check: any recipe delivered by a custom letter MUST use unlock 'none' or 'null'
        for rkey in mail_delivered_cooking:
            unlock_field = exported_cooking[rkey].split("/")[3].strip().lower()
            if unlock_field not in ("none", "null"):
                g5_errors.append(
                    f"Data/CookingRecipes['{rkey}'] delivered via mail has unlock '{unlock_field}' (must be 'none' or 'null' to block auto-mail trap)."
                )
        for rkey in mail_delivered_crafting:
            unlock_field = exported_crafting[rkey].split("/")[4].strip().lower()
            if unlock_field not in ("none", "null"):
                g5_errors.append(
                    f"Data/CraftingRecipes['{rkey}'] delivered via mail has unlock '{unlock_field}' (must be 'none' or 'null' to block auto-mail trap)."
                )

        gates.append(GateResult(
            5,
            "mail_and_recipe_grammar",
            not g5_errors,
            tuple(g5_errors),
            tuple(g5_warnings),
            f"Mail={len(exported_mail)}, CookingRecipes={len(exported_cooking)}, CraftingRecipes={len(exported_crafting)}",
        ))

        # === GATE 6: Quest Schema ===
        g6_errors: list[str] = []
        g6_warnings: list[str] = []
        for qkey, qval in exported_quests.items():
            fields = qval.split("/")
            qtype = fields[0] if fields else ""
            if qtype == "Fishing" or qtype not in VALID_QUEST_TYPES:
                g6_errors.append(f"Data/Quests['{qkey}'] has invalid/unsupported quest type '{qtype}'.")
                continue
            if qtype in REACTION_REQUIRED_QUEST_TYPES:
                if len(fields) != 10:
                    g6_errors.append(f"Data/Quests['{qkey}'] ({qtype}) requires 10 '/' fields including field 9 reaction text (got {len(fields)}).")
                elif not fields[9].strip():
                    g6_errors.append(f"Data/Quests['{qkey}'] ({qtype}) has empty mandatory field 9 reaction text.")
            else:
                if len(fields) != 9:
                    g6_errors.append(f"Data/Quests['{qkey}'] ({qtype}) requires 9 '/' fields (got {len(fields)}).")
            if len(fields) >= 5:
                for tok in fields[4].split():
                    if tok.startswith("(O){{ModId}}_"):
                        unqual = tok[3:]
                        if unqual not in exported_objects:
                            g6_errors.append(f"Data/Quests['{qkey}'] references unknown custom object '{tok}'.")

        gates.append(GateResult(
            6,
            "quest_schema",
            not g6_errors,
            tuple(g6_errors),
            tuple(g6_warnings),
            f"Verified {len(exported_quests)} Data/Quests entries",
        ))

        # === GATE 7: Data/Characters, FriendsAndFamily, FlowerDanceCanDance & Custom Gift Refs ===
        g7_errors: list[str] = []
        g7_warnings: list[str] = []
        faf = npc_entry.get("FriendsAndFamily")
        if faf is not None:
            if not isinstance(faf, dict):
                g7_errors.append("Data/Characters FriendsAndFamily must be an object.")
            else:
                internal_name = str(project_json.get("character", {}).get("internal_name") or "")
                for target_npc, rel_val in faf.items():
                    if target_npc.casefold() == "farmer" or target_npc in (npc_id, internal_name):
                        g7_errors.append(f"FriendsAndFamily cannot include self or farmer ('{target_npc}').")
                    if not isinstance(rel_val, str):
                        g7_errors.append(f"FriendsAndFamily['{target_npc}'] must be a string.")
                        continue
                    stripped = rel_val.strip()
                    if re.match(r"^my\s+", stripped, re.IGNORECASE):
                        g7_errors.append(f"FriendsAndFamily['{target_npc}'] starts with 'my ' ('{stripped}').")
                    if stripped.casefold() in ("friend", "friends"):
                        g7_errors.append(f"FriendsAndFamily['{target_npc}'] uses literal '{stripped}' instead of empty string ''.")

        attends_spring24 = any(p.get("Target") == "Data/Festivals/spring24" for p in changes)
        explicit_fd_setting = None
        raw_rt = project_json.get("character", {}).get("routine")
        if isinstance(raw_rt, dict) and isinstance(raw_rt.get("special_days"), dict):
            explicit_fd_setting = raw_rt["special_days"].get("flower_dance_can_dance")
        if attends_spring24 and npc_entry.get("CanBeRomanced") and explicit_fd_setting is not False:
            if npc_entry.get("FlowerDanceCanDance") is False:
                g7_errors.append(
                    "FlowerDanceCanDance is False for a romanceable NPC attending spring24 (should be omitted/null or True)."
                )

        kiss_idx = npc_entry.get("KissSpriteIndex")
        if isinstance(kiss_idx, int) and default_sprite_frames > 0 and kiss_idx >= default_sprite_frames:
            g7_errors.append(f"KissSpriteIndex {kiss_idx} exceeds sprite sheet frame count {default_sprite_frames}.")

        # Check custom object refs inside Data/NPCGiftTastes
        for p in changes:
            if p.get("Target") == "Data/NPCGiftTastes" and isinstance(p.get("Entries"), dict):
                for g_npc, g_val in p["Entries"].items():
                    g_fields = str(g_val).split("/")
                    for bucket_idx in (1, 3, 5, 7, 9):
                        if bucket_idx < len(g_fields):
                            for tok in g_fields[bucket_idx].split():
                                if tok.startswith("{{ModId}}_") and tok not in exported_objects:
                                    g7_errors.append(f"Data/NPCGiftTastes['{g_npc}'] references unknown custom item '{tok}'.")
                                elif tok.startswith("(O){{ModId}}_") and tok[3:] not in exported_objects:
                                    g7_errors.append(f"Data/NPCGiftTastes['{g_npc}'] references unknown custom item '{tok}'.")

        # Check dialogue.json & Characters/Dialogue/* for un-substituted {{ModId}} in Load JSON,
        # unknown custom item AcceptGift refs, and misrouted patio_* keys
        for dkey in dialogue_json:
            dkey_str = str(dkey)
            if "{{" in dkey_str:
                g7_errors.append(
                    f"assets/dialogue.json contains un-substituted CP token key '{dkey_str}'; "
                    "Load JSON files do not evaluate {{ModId}} — emit via EditData instead."
                )
            if dkey_str.startswith("patio_"):
                g7_errors.append(
                    f"assets/dialogue.json contains '{dkey_str}'; patio_<Npc> must target Characters/Dialogue/MarriageDialogue<Npc>."
                )
        for p in changes:
            target = str(p.get("Target") or "")
            if p.get("Action") != "EditData" or not target.startswith("Characters/Dialogue/") or not isinstance(p.get("Entries"), dict):
                continue
            is_marriage_dlg = target.startswith("Characters/Dialogue/MarriageDialogue")
            for dkey in p["Entries"]:
                dkey_str = str(dkey)
                if not is_marriage_dlg and dkey_str.startswith("patio_"):
                    g7_errors.append(
                        f"{target}['{dkey_str}'] must target Characters/Dialogue/MarriageDialogue<Npc>, not regular dialogue."
                    )
                gift_tok_match = re.fullmatch(
                    r"Accept(?:Birthday)?Gift_(?:\([A-Za-z]+\))?(\{\{ModId\}\}_[A-Za-z][A-Za-z0-9_]*)",
                    dkey_str,
                )
                if gift_tok_match:
                    unqual_item = gift_tok_match.group(1)
                    if unqual_item not in exported_objects:
                        g7_errors.append(
                            f"{target}['{dkey_str}'] references unknown custom object '{unqual_item}'."
                        )

        gates.append(GateResult(
            7,
            "characters_social_and_dance",
            not g7_errors,
            tuple(g7_errors),
            tuple(g7_warnings),
            f"FriendsAndFamily={len(faf) if isinstance(faf, dict) else 0}, FlowerDanceCanDance={npc_entry.get('FlowerDanceCanDance')!r}",
        ))

        # === GATE 8: Structured [MEETC#TE:<anchor>] LogName Coverage & SMAPI Parser Round-Trip ===
        g8_errors: list[str] = []
        g8_warnings: list[str] = []
        seen_schemes: set[str] = set()
        for idx, patch in enumerate(changes):
            log_name = patch.get("LogName")
            target = str(patch.get("Target") or "")
            if not isinstance(log_name, str) or not log_name.strip():
                g8_errors.append(f"Patch #{idx} ({target}) missing LogName.")
                continue
            anchor = extract_log_name_anchor(log_name)
            if anchor is None:
                g8_errors.append(f"Patch #{idx} LogName '{log_name}' missing valid [MEETC#TE:<anchor>] tag.")
                continue
            parsed = parse_studio_anchor(anchor)
            if parsed is None or parsed.scheme not in ANCHOR_SCHEMES:
                g8_errors.append(f"Patch #{idx} anchor '{anchor}' is not a valid 12-scheme StudioAnchor.")
                continue
            from_file_low = str(patch.get("FromFile") or "").replace("\\", "/").lower()
            target_low = target.replace("\\", "/").lower()
            if (
                any(seg in from_file_low for seg in ("event_props/", "event_outfits/", "event_assets/outfits/", "event_actors/", "event_maps/"))
                or "/eventprops/" in target_low
            ) and parsed.scheme != "story":
                g8_errors.append(
                    f"Patch #{idx} ({target} <- {patch.get('FromFile')}) is a Heart Event asset but tagged '{anchor}' instead of 'story:'."
                )
            seen_schemes.add(parsed.scheme)
            # Round-trip through smapi_log_parser.py
            action_kind = "load" if patch.get("Action") == "Load" else "data"
            sim_line = (
                f"[12:00:00 ERROR Content Patcher] Can't apply {action_kind} patch "
                f'"{log_name}" to {target}: simulated verification error.'
            )
            diags = parse_smapi_log_for_mod(
                sim_line,
                mod_id=mod_id,
                npc_internal_name=str(project_json.get("character", {}).get("internal_name") or ""),
                npc_id=npc_id,
                character=project_json.get("character") if isinstance(project_json, dict) else None,
            )
            if not diags or not diags[0].studio_anchor:
                g8_errors.append(f"Patch #{idx} LogName '{log_name}' did not round-trip to a studio_anchor in smapi_log_parser.")
            else:
                rt_parsed = parse_studio_anchor(diags[0].studio_anchor)
                if rt_parsed is None or rt_parsed.scheme != parsed.scheme:
                    g8_errors.append(
                        f"Patch #{idx} LogName anchor '{anchor}' round-tripped to mismatched '{diags[0].studio_anchor}'."
                    )

        gates.append(GateResult(
            8,
            "log_name_anchor_roundtrip",
            not g8_errors,
            tuple(g8_errors),
            tuple(g8_warnings),
            f"{len(changes)}/{len(changes)} patches tagged across {len(seen_schemes)} schemes ({', '.join(sorted(seen_schemes))})",
        ))

        # === GATE 9: Live Stardew 1.6.15 Map Walkability & Festival Crowd Safety ===
        g9_errors: list[str] = []
        g9_warnings: list[str] = []
        doc_for_maps = project_json if isinstance(project_json, dict) else None
        home_loc = ""
        if isinstance(npc_entry.get("Home"), list) and npc_entry["Home"]:
            home_loc = str(npc_entry["Home"][0].get("Location") or "")

        checked_tiles = 0
        tier1_maps = 0
        tier3_maps = 0

        def _check_map_tile(context_label: str, loc: str, x: int, y: int) -> None:
            nonlocal checked_tiles, tier1_maps, tier3_maps
            try:
                geom = resolve_map_geometry(loc, document=doc_for_maps, game_root=live_root)
            except (MapGeometryError, OSError) as exc:
                g9_warnings.append(f"{context_label}: could not resolve map '{loc}' ({exc}).")
                return
            checked_tiles += 1
            if geom.source_tier == 1:
                tier1_maps += 1
            elif geom.source_tier == 3:
                tier3_maps += 1
            if not geom.in_bounds(x, y):
                g9_errors.append(f"{context_label}: tile ({x}, {y}) is out of bounds on '{loc}' ({geom.width}x{geom.height}).")
            elif not geom.is_walkable(x, y):
                near = geom.nearest_walkable(x, y, max_radius=8)
                g9_errors.append(
                    f"{context_label}: tile ({x}, {y}) is {geom.tile_status(x, y)} on '{loc}' (tier {geom.source_tier}, nearest walkable: {near})."
                )

        # 9a. Schedule stop tiles
        for sched_key, loc, sx, sy in _extract_schedule_tile_checks(schedule_json, home_loc):
            _check_map_tile(f"schedule[{sched_key}]", loc, sx, sy)

        # 9b. Festival placement tiles, reserved script overwrite protection & vanilla crowd collision checks
        for patch in changes:
            target = str(patch.get("Target") or "")
            if not target.startswith("Data/Festivals/"):
                continue
            fid = target.split("/", 2)[2]
            fdef = ACTIVE_FESTIVAL_BY_ID.get(fid)
            fest_entries = patch.get("Entries")
            if isinstance(fest_entries, dict):
                live_fest_keys: set[str] = set()
                if live_content_root is not None and fid.casefold() != "festivaldates":
                    try:
                        live_fest_keys = set(_cached_festival_data(str(live_content_root), fid).keys())
                    except Exception:
                        live_fest_keys = set()
                for fkey in fest_entries:
                    fkey_str = str(fkey)
                    if is_reserved_festival_entry_key(fkey_str):
                        g9_errors.append(
                            f"festival[{fid}]: EditData Entries key '{fkey_str}' overwrites a reserved Stardew Valley 1.6 festival cutscene/control script."
                        )
                    elif live_fest_keys and fkey_str in live_fest_keys:
                        g9_errors.append(
                            f"festival[{fid}]: EditData Entries key '{fkey_str}' overwrites an existing vanilla Stardew Valley 1.6 Data/Festivals/{fid} entry."
                        )
            for op in patch.get("TextOperations") or ():
                if not isinstance(op, dict) or op.get("Operation") != "Append":
                    continue
                op_target = op.get("Target") or []
                if len(op_target) != 2 or op_target[0] != "Entries":
                    continue
                field_name = str(op_target[1])
                if "_additionalCharacters" not in field_name:
                    continue
                is_y2 = field_name.endswith("_y2")
                is_main = field_name.startswith(("MainEvent_", "Main-Event_"))
                phase = "main_event" if is_main else "set_up"
                map_name = (fdef.y2_map if is_y2 else fdef.y1_map) if fdef is not None else ""
                for entry_str in str(op.get("Value") or "").split("/"):
                    etoks = entry_str.strip().split()
                    if len(etoks) >= 4 and etoks[1].lstrip("-").isdigit() and etoks[2].lstrip("-").isdigit():
                        fx, fy = int(etoks[1]), int(etoks[2])
                        if map_name:
                            _check_map_tile(f"festival[{fid}:{field_name}]", map_name, fx, fy)
                        if fid == "winter25" and (fx, fy) in WINTER_STAR_CUTSCENE_WALKWAY:
                            g9_errors.append(
                                f"festival[{fid}:{field_name}]: tile ({fx}, {fy}) blocks the Winter Star cutscene walkway."
                            )
                        if fid == "spring24" and is_main and (fx, fy) in FLOWER_DANCE_WARP_FARMERS_TILES:
                            g9_errors.append(
                                f"festival[{fid}:{field_name}]: tile ({fx}, {fy}) collides with Flower Dance warpFarmers multiplayer slot."
                            )
                        if live_content_root is not None and fdef is not None:
                            try:
                                crowd = load_festival_crowd(
                                    fid,
                                    year=2 if is_y2 else 1,
                                    phase=phase,
                                    content_root=live_content_root,
                                )
                                for actor in crowd:
                                    if actor.x == fx and actor.y == fy:
                                        g9_errors.append(
                                            f"festival[{fid}:{field_name}]: tile ({fx}, {fy}) collides with vanilla NPC '{actor.name}'."
                                        )
                            except Exception as exc:
                                g9_warnings.append(f"festival[{fid}]: could not load live crowd ({exc}).")

        # 9c. Heart Event actor start tiles (vanilla + world locations)
        for patch in changes:
            target = str(patch.get("Target") or "")
            if patch.get("Action") != "EditData" or not target.startswith("Data/Events/"):
                continue
            loc = target.removeprefix("Data/Events/")
            if loc == "Temp":
                continue
            entries = patch.get("Entries") if isinstance(patch.get("Entries"), dict) else {}
            for ev_key, script in entries.items():
                if not isinstance(script, str):
                    continue
                # Branch continuation keys don't have a 3-field header (music/cam/actors)
                if "/" not in ev_key and len(script.split("/")) > 0 and script.split("/")[0].startswith(("speak ", "emote ", "pause ", "move ", "showFrame ", "message ")):
                    continue
                for actor_name, ax, ay in _parse_event_header_actors(script):
                    _check_map_tile(f"event[{loc}:{ev_key.split('/', 1)[0]}:{actor_name}]", loc, ax, ay)

        gates.append(GateResult(
            9,
            "map_walkability_and_crowd_safety",
            not g9_errors,
            tuple(g9_errors),
            tuple(g9_warnings),
            f"Checked {checked_tiles} tiles ({tier1_maps} Tier 1 live Stardew 1.6.15, {tier3_maps} Tier 3 custom interiors)",
        ))

        # === GATE 10: Cross-Reference Integrity & Zero Validation Errors ===
        g10_errors: list[str] = []
        g10_warnings: list[str] = []

        # Verify TriggerActions reference defined mail/quests
        for p in changes:
            if p.get("Target") == "Data/TriggerActions" and isinstance(p.get("Entries"), dict):
                for tid, tdata in p["Entries"].items():
                    if not isinstance(tdata, dict):
                        continue
                    act = str(tdata.get("Action") or "").strip()
                    atoks = act.split()
                    if len(atoks) >= 3 and atoks[0] == "AddMail":
                        mref = atoks[2]
                        if mref.startswith("{{ModId}}_") and mref not in exported_mail:
                            g10_errors.append(f"TriggerAction '{tid}' references missing mail '{mref}'.")
                    elif len(atoks) >= 2 and atoks[0] == "AddQuest":
                        qref = atoks[1]
                        if qref.startswith("{{ModId}}_") and qref not in exported_quests:
                            g10_errors.append(f"TriggerAction '{tid}' references missing quest '{qref}'.")

        # Verify Data/Events addItem custom object references exist in Data/Objects
        for p in changes:
            if str(p.get("Target") or "").startswith("Data/Events/") and isinstance(p.get("Entries"), dict):
                for ekey, script in p["Entries"].items():
                    for match in re.finditer(r"addItem\s+(\(O\)\{\{ModId\}\}_[A-Za-z][A-Za-z0-9_]*)", str(script)):
                        unqual = match.group(1)[3:]
                        if unqual not in exported_objects:
                            g10_errors.append(f"Event '{ekey}' addItem references unknown custom object '{match.group(1)}'.")

        # Verify embedded validation.json has zero errors
        val_errors = [item for item in validation_json if isinstance(item, dict) and item.get("level") == "error"]
        if val_errors:
            g10_errors.append(f"Embedded validation.json contains {len(val_errors)} error(s): {val_errors[0].get('message')}")

        prior_error_total = sum(len(g.errors) for g in gates)
        if prior_error_total:
            g10_errors.append(f"{prior_error_total} error(s) reported across Gates 1-9.")

        gates.append(GateResult(
            10,
            "zero_errors_and_broken_refs",
            not g10_errors,
            tuple(g10_errors),
            tuple(g10_warnings),
            "All cross-asset references intact and 0 validation errors",
        ))

    total_errors = sum(len(g.errors) for g in gates[:-1]) + sum(
        1 for err in gates[-1].errors if not err.endswith("reported across Gates 1-9.")
    )
    total_warnings = sum(len(g.warnings) for g in gates)
    passed = all(g.passed for g in gates)
    return VerificationReport(
        passed=passed,
        gates=tuple(gates),
        total_errors=total_errors,
        total_warnings=total_warnings,
        live_game_root_used=live_root is not None,
        mod_id=mod_id,
        npc_id=npc_id,
        patch_count=len(changes),
    )


def verify_project_dir(
    project_dir: str | Path,
    *,
    game_root: str | Path | None = DEFAULT_GAME_ROOT,
) -> VerificationReport:
    """Validate, build, and run all 10 verification gates on a project folder."""
    archive_bytes = _export_project_dir(Path(project_dir))
    return verify_mod_archive(archive_bytes, game_root=game_root)


def verify_synthetic(*, game_root: str | Path | None = DEFAULT_GAME_ROOT) -> VerificationReport:
    """Build synthetic full-feature character ``Maren``, export ZIP, and verify all 10 gates."""
    with tempfile.TemporaryDirectory(prefix="meetcute_verify_") as tmp:
        built = build_synthetic_full_project(Path(tmp))
        doc = built["document"]
        proj_root = built["project_root"]
        project_file = built["project_file"]
        portrait = resolve_artwork(doc, project_file, "portrait")
        sprite = resolve_artwork(doc, project_file, "sprite")
        appearances: dict[str, dict[str, Path]] = {}
        for variant in ("spring", "summer", "fall", "winter", "beach"):
            sheets: dict[str, Path] = {}
            for kind in ("portrait", "sprite"):
                resolved = resolve_artwork(doc, project_file, kind, variant=variant)
                if resolved is not None:
                    sheets[kind] = resolved
            if sheets:
                appearances[variant] = sheets
        issues = validate_character(
            doc["character"],
            portrait,
            sprite,
            appearances=appearances,
            world=doc.get("world"),
            project_root=proj_root,
            event_assets=doc.get("event_assets"),
        )
        errors = [i for i in issues if i.get("level") == "error"]
        if errors:
            raise AssertionError(f"Synthetic project failed validate_character: {errors}")
        archive_bytes = build_mod_archive(
            doc["character"],
            portrait,
            sprite,
            appearances=appearances,
            world=doc.get("world"),
            project_root=proj_root,
            project_document=doc,
            event_assets=doc.get("event_assets"),
        )
        return verify_mod_archive(archive_bytes, game_root=game_root)


def _format_human_report(report: VerificationReport) -> str:
    passed_count = sum(1 for g in report.gates if g.passed)
    lines = [
        f"MEETC#TE Full-Mod Export Verification: {'PASS' if report.passed else 'FAIL'} "
        f"({passed_count}/{len(report.gates)} gates, {report.total_errors} errors, {report.total_warnings} warnings)",
        f"Mod: {report.mod_id} | NPC: {report.npc_id} | Patches: {report.patch_count} | "
        f"Game maps: {'LIVE Stardew 1.6.15 (Tier 1)' if report.live_game_root_used else 'Offline fallback (Tier 4)'}",
        "",
    ]
    for gate in report.gates:
        mark = "PASS" if gate.passed else "FAIL"
        lines.append(f"  [{mark}] Gate {gate.gate:2d} ({gate.name}): {gate.details}")
        for err in gate.errors:
            lines.append(f"         ERROR: {err}")
        for warn in gate.warnings:
            lines.append(f"         WARN:  {warn}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run 10 deterministic Stardew Valley 1.6.15 verification gates on a MEETC#TE mod export."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("archive", nargs="?", help="Path to exported [CP] *.zip archive.")
    group.add_argument("--project", type=Path, help="Path to MEETC#TE project directory or character.json.")
    group.add_argument("--synthetic", action="store_true", help="Build and verify synthetic full-feature character Maren.")
    parser.add_argument(
        "--game-root",
        type=Path,
        default=DEFAULT_GAME_ROOT,
        help="Path to Stardew Valley Contents/install folder for live Tier 1 map checks.",
    )
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON report.")
    args = parser.parse_args(argv)

    if args.synthetic:
        report = verify_synthetic(game_root=args.game_root)
    elif args.project is not None:
        report = verify_project_dir(args.project, game_root=args.game_root)
    else:
        report = verify_mod_archive(args.archive, game_root=args.game_root)

    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(_format_human_report(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
