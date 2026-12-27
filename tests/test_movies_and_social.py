"""Unit tests for meetcute_core.movies_festivals and meetcute_core.social_circle.

Covers:
- Complete verified Stardew Valley 1.6.15 offline catalog (8 movies, 9 genre tags,
  5 scene ResponsePoints, 24 concessions, 13 concession tags).
- Live load_movie_catalog() augmentation against the mounted Stardew 1.6.15
  installation (and clean offline fallback when unavailable).
- Lossless parse/serialize round-trip and validation for MovieTastes.
- Exact Content Patcher 2.x compilation for Data/MoviesReactions (Entries key ==
  NPCName, exact C# Id casing, deterministic first-match-wins reaction ordering,
  4 response values including reject, $npc script expansion), Data/ConcessionTastes
  (Entries key == Name), Characters/Dialogue/<Npc> (MovieInvitation + RejectMovieTicket_*),
  and Strings/Characters (MovieInvite_Spouse_<Npc>), all with structured LogName tags.
- SocialLink lossless round-trip preserving existing character["relationships"]
  story outlines and extra fields, normalize_game_relation() Stardew "my {0}" grammar,
  preview_gossip_sentence(), compile_friends_and_family(), and validate_social_circle().
- Strict zero-Qt-import AST boundary audit for both pure-Python modules.
"""
from __future__ import annotations

import ast
import copy
from pathlib import Path
import unittest

from meetcute_core.movies_festivals import (
    ACTIVE_FESTIVAL_DEFS,
    CONCESSION_TAGS,
    MOVIE_GENRE_TAGS,
    MOVIE_RESPONSE_POINTS,
    MOVIE_RESPONSES,
    PASSIVE_FESTIVAL_DEFS,
    VANILLA_CONCESSIONS,
    VANILLA_CONCESSION_BY_NAME,
    VANILLA_MOVIES,
    VANILLA_MOVIE_BY_ID,
    ConcessionTastes,
    MovieReactionRule,
    MovieResponseLine,
    MovieSpecialResponses,
    MovieTastes,
    MovieValidationError,
    compile_concession_tastes_entry,
    compile_movie_patches,
    compile_movies_reactions_entry,
    load_movie_catalog,
    movies_issues,
    movies_structure_issues,
    parse_movie_tastes,
    serialize_movie_tastes,
    validate_movie_tastes,
)
from meetcute_core.social_circle import (
    VANILLA_RELATIVE_PRESETS,
    SocialLink,
    compile_friends_and_family,
    exports_to_friends_and_family,
    normalize_game_relation,
    parse_social_circle,
    preview_gossip_sentence,
    resolve_social_npc_id,
    serialize_social_circle,
    validate_social_circle,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVE_STARDEW_ROOT = Path("/Volumes/Just for Fun/SteamLibrary/steamapps/common/Stardew Valley/Contents")


class TestMovieCatalog(unittest.TestCase):
    def test_bundled_catalog_has_exact_16_counts_and_entries(self) -> None:
        self.assertEqual(len(VANILLA_MOVIES), 8)
        self.assertEqual(
            [m.id for m in VANILLA_MOVIES],
            [
                "spring_movie_0",
                "spring_movie_1",
                "summer_movie_0",
                "summer_movie_1",
                "fall_movie_0",
                "fall_movie_1",
                "winter_movie_0",
                "winter_movie_1",
            ],
        )
        for movie in VANILLA_MOVIES:
            self.assertTrue(movie.title)
            self.assertTrue(movie.description)
            self.assertIn(movie.season, ("spring", "summer", "fall", "winter"))
            self.assertTrue(movie.tags)
            for tag in movie.tags:
                self.assertIn(tag, MOVIE_GENRE_TAGS)

        self.assertEqual(len(MOVIE_GENRE_TAGS), 9)
        self.assertEqual(
            set(MOVIE_GENRE_TAGS),
            {"action", "art", "classic", "comedy", "documentary", "family", "horror", "romance", "sci-fi"},
        )
        self.assertEqual(len(MOVIE_RESPONSE_POINTS), 5)
        self.assertEqual(
            set(MOVIE_RESPONSE_POINTS),
            {"sprout_leave", "PK_villain", "mysterium_shadow", "guyEnters", "zuzucityexpress_mind_heart"},
        )
        self.assertEqual(VANILLA_MOVIE_BY_ID["fall_movie_0"].response_points, ("mysterium_shadow",))
        self.assertEqual(
            VANILLA_MOVIE_BY_ID["winter_movie_1"].response_points,
            ("guyEnters", "zuzucityexpress_mind_heart"),
        )

        self.assertEqual(len(VANILLA_CONCESSIONS), 24)
        self.assertEqual(len(CONCESSION_TAGS), 13)
        self.assertEqual(
            set(CONCESSION_TAGS),
            {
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
            },
        )
        # Verified 1.6.15 quirk: Black Licorice has empty tags and matches only by exact name.
        self.assertEqual(VANILLA_CONCESSION_BY_NAME["Black Licorice"].tags, ())
        self.assertEqual(VANILLA_CONCESSION_BY_NAME["Jasmine Tea"].tags, ("Drink", "Hot", "Healthy"))
        self.assertEqual(VANILLA_CONCESSION_BY_NAME["Stardrop Sorbet"].price, 1250)

        # Unified festival definitions re-exported from routine.py
        self.assertEqual(len(ACTIVE_FESTIVAL_DEFS), 8)
        self.assertEqual(len(PASSIVE_FESTIVAL_DEFS), 4)

    def test_load_movie_catalog_fallback_when_unavailable(self) -> None:
        bundled = load_movie_catalog(None)
        self.assertEqual(bundled.source, "bundled")
        self.assertEqual(len(bundled.movies), 8)
        self.assertEqual(len(bundled.concessions), 24)
        self.assertIsNone(bundled.game_content_root)

        missing = load_movie_catalog(Path("/nonexistent/stardew/path"))
        self.assertEqual(missing.source, "bundled")
        self.assertEqual(len(missing.movies), 8)
        self.assertEqual(len(missing.concessions), 24)

    @unittest.skipUnless(LIVE_STARDEW_ROOT.exists(), "Mounted Stardew Valley 1.6.15 drive not present")
    def test_load_movie_catalog_live_stardew_16_install(self) -> None:
        live = load_movie_catalog(LIVE_STARDEW_ROOT)
        self.assertEqual(live.source, "live")
        self.assertIsNotNone(live.game_content_root)
        self.assertEqual(len(live.movies), 8)
        self.assertEqual(len(live.concessions), 24)
        self.assertEqual(len(live.genre_tags), 9)
        self.assertEqual(len(live.response_points), 5)
        self.assertEqual(len(live.concession_tags), 13)

        live_by_id = {m.id: m for m in live.movies}
        self.assertEqual(live_by_id["fall_movie_0"].title, "Mysterium")
        self.assertEqual(live_by_id["fall_movie_0"].tags, ("horror", "art"))
        self.assertEqual(live_by_id["fall_movie_0"].response_points, ("mysterium_shadow",))
        self.assertIn("midnight veil", live_by_id["fall_movie_0"].description)
        self.assertEqual(live_by_id["winter_movie_1"].title, "The Zuzu City Express")
        self.assertEqual(
            live_by_id["winter_movie_1"].response_points,
            ("guyEnters", "zuzucityexpress_mind_heart"),
        )

        live_conc = {c.name: c for c in live.concessions}
        self.assertEqual(live_conc["Cotton Candy"].display_name, "Cotton Candy")
        self.assertTrue(live_conc["Cotton Candy"].description)
        self.assertEqual(live_conc["Black Licorice"].tags, ())
        self.assertEqual(live_conc["Truffle Popcorn"].tags, ("Gourmet", "Salty"))


class TestMovieTastesRoundTripAndCompiler(unittest.TestCase):
    def _sample_tastes(self) -> MovieTastes:
        return MovieTastes(
            version=1,
            invite_dialogue="A matinee together? Count me in, @.$h",
            spouse_invite_dialogue="Date night at the theater! I'll grab the tickets, @.$l",
            reject_movie_dialogue="I'd rather skip that one today.$s",
            reactions=(
                # Deliberately put fallback tier BEFORE specific film to test compiler ordering!
                MovieReactionRule(
                    id="reaction_love_default",
                    tag="love",
                    response="love",  # Compiler must force Response='like' on tier fallback rows
                    special_responses=MovieSpecialResponses(
                        before_movie=MovieResponseLine(text="I've been looking forward to this!$h"),
                        after_movie=MovieResponseLine(text="Every frame was worth it.$h"),
                    ),
                ),
                MovieReactionRule(
                    id="reaction_horror_genre",
                    tag="horror",
                    response="like",
                ),
                MovieReactionRule(
                    id="reaction_fall_0",
                    tag="fall_movie_0",
                    response="love",
                    special_responses=MovieSpecialResponses(
                        before_movie=MovieResponseLine(text="Mysterium always keeps me guessing."),
                        during_movie=MovieResponseLine(
                            text="Watch the curtains!$u",
                            script="emote $npc 20",
                            response_point="mysterium_shadow",
                        ),
                        after_movie=MovieResponseLine(text="Did you catch that final twist?$h"),
                    ),
                ),
                MovieReactionRule(
                    id="reaction_penny_pam",
                    tag="*",
                    response="like",
                    whitelist=("Pam",),
                    special_responses=MovieSpecialResponses(
                        before_movie=MovieResponseLine(text="Nice to see Pam out enjoying a show."),
                    ),
                ),
                MovieReactionRule(
                    id="reaction_sapling_reject",
                    tag="spring_movie_0",
                    response="reject",
                ),
            ),
            concessions=ConcessionTastes(
                loved=("Jasmine Tea", "Truffle Popcorn", "Jasmine Tea"),
                liked=("Gourmet", "Sweet"),
                disliked=("Joja", "Black Licorice"),
            ),
            reject_dialogues={
                "RejectMovieTicket_AlreadyWatchedThisWeek": "We already went this week, @! Let's go again soon.",
            },
            extra={"author_note": "Keep this metadata intact"},
        )

    def test_lossless_parse_and_serialize_round_trip(self) -> None:
        original = self._sample_tastes()
        serialized = serialize_movie_tastes(original)
        reparsed = parse_movie_tastes(serialized)
        self.assertEqual(reparsed, original)
        self.assertEqual(serialized["author_note"], "Keep this metadata intact")
        self.assertEqual(serialize_movie_tastes(reparsed), serialized)

        # Missing / empty input defaults cleanly
        empty = parse_movie_tastes(None)
        self.assertTrue(empty.is_empty)
        self.assertEqual(empty.version, 1)
        self.assertEqual(serialize_movie_tastes(empty)["reactions"], [])
        self.assertEqual(
            serialize_movie_tastes(empty)["concessions"],
            {"loved": [], "liked": [], "disliked": []},
        )

    def test_compile_movies_reactions_ordering_id_casing_and_script_expansion(self) -> None:
        npc_id = "{{ModId}}_Maren"
        tastes = self._sample_tastes()
        entry = compile_movies_reactions_entry(tastes, npc_id)
        self.assertIsNotNone(entry)
        assert entry is not None

        self.assertEqual(entry["NPCName"], npc_id)
        reactions = entry["Reactions"]
        self.assertEqual(len(reactions), 5)

        # Strict Stardew 1.6.15 first-match-wins ordering:
        # specific movies -> genre tags -> '*' (whitelist first) -> fallback tiers
        self.assertEqual(
            [r["Tag"] for r in reactions],
            ["fall_movie_0", "spring_movie_0", "horror", "*", "love"],
        )

        # Canonical C# 'Id' casing (NOT 'ID')
        for r in reactions:
            self.assertIn("Id", r)
            self.assertNotIn("ID", r)
            self.assertTrue(r["Id"])
            self.assertIn(r["Response"], MOVIE_RESPONSES)

        # Specific movie SpecialResponses + $npc script expansion + leading '/'
        fall_rule = reactions[0]
        self.assertEqual(fall_rule["Response"], "love")
        during = fall_rule["SpecialResponses"]["DuringMovie"]
        self.assertEqual(during["ResponsePoint"], "mysterium_shadow")
        self.assertEqual(during["Script"], "/emote {{ModId}}_Maren 20")
        self.assertEqual(during["Text"], "Watch the curtains!$u")

        # 4th response value 'reject' preserved
        self.assertEqual(reactions[1]["Tag"], "spring_movie_0")
        self.assertEqual(reactions[1]["Response"], "reject")
        self.assertIsNone(reactions[1]["SpecialResponses"])

        # Whitelist preserved
        self.assertEqual(reactions[3]["Whitelist"], ["Pam"])

        # Fallback tier row forced to Response='like' per vanilla 1.6.15 convention
        self.assertEqual(reactions[4]["Tag"], "love")
        self.assertEqual(reactions[4]["Response"], "like")
        self.assertIsNone(reactions[4]["SpecialResponses"]["DuringMovie"])

    def test_compile_concession_tastes_dedupes_and_keys_on_name(self) -> None:
        npc_id = "MeetCute.Maren_Maren"
        entry = compile_concession_tastes_entry(self._sample_tastes(), npc_id)
        self.assertEqual(
            entry,
            {
                "Name": npc_id,
                "LovedTags": ["Jasmine Tea", "Truffle Popcorn"],
                "LikedTags": ["Gourmet", "Sweet"],
                "DislikedTags": ["Joja", "Black Licorice"],
            },
        )
        self.assertIsNone(compile_concession_tastes_entry(MovieTastes(), npc_id))

    def test_compile_movie_patches_exact_cp_2x_keying_and_log_names(self) -> None:
        npc_id = "{{ModId}}_Maren"
        patches = compile_movie_patches(self._sample_tastes(), npc_id, mod_id="{{ModId}}")
        self.assertEqual(
            [p["Target"] for p in patches],
            [
                "Data/MoviesReactions",
                "Data/ConcessionTastes",
                f"Characters/Dialogue/{npc_id}",
                "Strings/Characters",
            ],
        )

        # Data/MoviesReactions: Entries key MUST match NPCName verbatim
        rx_patch = patches[0]
        self.assertEqual(rx_patch["Action"], "EditData")
        self.assertIn("[MEETC#TE:movie:]", rx_patch["LogName"])
        self.assertIn(npc_id, rx_patch["Entries"])
        self.assertEqual(rx_patch["Entries"][npc_id]["NPCName"], npc_id)

        # Data/ConcessionTastes: Entries key MUST match Name verbatim
        conc_patch = patches[1]
        self.assertEqual(conc_patch["Action"], "EditData")
        self.assertIn("[MEETC#TE:movie:concessions]", conc_patch["LogName"])
        self.assertIn(npc_id, conc_patch["Entries"])
        self.assertEqual(conc_patch["Entries"][npc_id]["Name"], npc_id)

        # Characters/Dialogue/<Npc>: MovieInvitation + RejectMovieTicket_*
        dlg_patch = patches[2]
        self.assertEqual(dlg_patch["Action"], "EditData")
        self.assertIn("[MEETC#TE:movie:invites]", dlg_patch["LogName"])
        self.assertEqual(
            dlg_patch["Entries"]["MovieInvitation"],
            "A matinee together? Count me in, @.$h",
        )
        self.assertEqual(
            dlg_patch["Entries"]["RejectMovieTicket_DontWantToSeeThatMovie"],
            "I'd rather skip that one today.$s",
        )
        self.assertEqual(
            dlg_patch["Entries"]["RejectMovieTicket_AlreadyWatchedThisWeek"],
            "We already went this week, @! Let's go again soon.",
        )

        # Strings/Characters: MovieInvite_Spouse_<Npc>
        spouse_patch = patches[3]
        self.assertEqual(spouse_patch["Action"], "EditData")
        self.assertIn("[MEETC#TE:movie:invites]", spouse_patch["LogName"])
        self.assertEqual(
            spouse_patch["Entries"][f"MovieInvite_Spouse_{npc_id}"],
            "Date night at the theater! I'll grab the tickets, @.$l",
        )

        # Empty MovieTastes emits zero patches
        self.assertEqual(compile_movie_patches(MovieTastes(), npc_id), [])

    def test_auto_reaction_ids_whitelist_tiebreak_and_partial_patches(self) -> None:
        npc_id = "{{ModId}}_Alder"
        tastes = MovieTastes(
            reactions=(
                MovieReactionRule(tag="horror", response="like"),
                MovieReactionRule(tag="horror", response="love", whitelist=("Abigail",)),
                MovieReactionRule(tag="fall_movie_0", response="like"),
                MovieReactionRule(tag="fall_movie_0", response="love", whitelist=("Abigail",)),
            ),
            spouse_invite_dialogue="Let's catch the evening showing, @.$h",
        )
        patches = compile_movie_patches(tastes, npc_id)
        self.assertEqual([p["Target"] for p in patches], ["Data/MoviesReactions", "Strings/Characters"])
        reactions = patches[0]["Entries"][npc_id]["Reactions"]
        # Specific movie w/ whitelist -> specific movie -> genre w/ whitelist -> genre
        self.assertEqual(
            [(r["Tag"], r["Whitelist"]) for r in reactions],
            [
                ("fall_movie_0", ["Abigail"]),
                ("fall_movie_0", []),
                ("horror", ["Abigail"]),
                ("horror", []),
            ],
        )
        ids = [r["Id"] for r in reactions]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(ids))

    def test_parse_accepts_flat_and_pascalcase_special_responses(self) -> None:
        flat_parsed = parse_movie_tastes({
            "reactions": [
                {
                    "tag": "winter_movie_1",
                    "response": "love",
                    "before_movie": {"text": "Classic cinema!", "script": "", "response_point": ""},
                    "during_movie": {"text": "Oh!", "script": "/emote $npc 16", "response_point": "guyEnters"},
                },
                {
                    "Tag": "fall_movie_1",
                    "Response": "dislike",
                    "SpecialResponses": {
                        "AfterMovie": {"Text": "Too loud for me.", "Script": None, "ResponsePoint": None},
                    },
                },
            ],
        })
        self.assertEqual(len(flat_parsed.reactions), 2)
        self.assertEqual(flat_parsed.reactions[0].before_movie.text, "Classic cinema!")  # type: ignore[union-attr]
        self.assertEqual(flat_parsed.reactions[0].during_movie.response_point, "guyEnters")  # type: ignore[union-attr]
        self.assertEqual(flat_parsed.reactions[1].after_movie.text, "Too loud for me.")  # type: ignore[union-attr]

    def test_validate_movie_tastes_catches_errors_and_warnings(self) -> None:
        bad = MovieTastes(
            invite_dialogue="Watch {{ModId}} tonight!",
            reactions=(
                MovieReactionRule(
                    id="r1",
                    tag="spring_movie_0",
                    response="reject",
                    special_responses=MovieSpecialResponses(
                        during_movie=MovieResponseLine(
                            text="Look at that!$9",
                            script='/message "unclosed quote',
                            response_point="mysterium_shadow",
                        ),
                    ),
                ),
                MovieReactionRule(
                    id="r2",
                    tag="spring_movie_0",
                    response="love",
                ),
            ),
            concessions=ConcessionTastes(
                loved=("Jasmine Tea", "Custom Berry Tart"),
                disliked=("Jasmine Tea",),
            ),
        )
        issues = validate_movie_tastes(bad, portrait_frames=6)
        errors = [i for i in issues if i["level"] == "error"]
        warnings = [i for i in issues if i["level"] == "warning"]

        self.assertTrue(any("invite_dialogue" in e["field"] for e in errors))
        self.assertTrue(any("exceeds" in e["message"] for e in errors))
        self.assertTrue(any("unclosed double quote" in e["message"] for e in errors))
        self.assertTrue(any("Duplicate movie reaction" in e["message"] for e in errors))

        self.assertTrue(any("mysterium_shadow" in w["message"] for w in warnings))
        self.assertTrue(any("reject_movie_dialogue" in w["field"] for w in warnings))
        self.assertTrue(any("Custom Berry Tart" in w["message"] for w in warnings))
        self.assertTrue(any("both loved and disliked" in w["message"] for w in warnings))

        with self.assertRaises(MovieValidationError):
            compile_movie_patches(bad, "{{ModId}}_Maren")

        self.assertTrue(movies_structure_issues({"version": 99, "reactions": "bad"}))
        self.assertEqual(movies_issues({"name": "Maren"}), [])


class TestSocialCircle(unittest.TestCase):
    def test_normalize_game_relation_enforces_stardew_my_grammar(self) -> None:
        self.assertEqual(normalize_game_relation("rival"), "rival")
        self.assertEqual(normalize_game_relation("Mentor"), "mentor")
        self.assertEqual(normalize_game_relation("my rival"), "rival")
        self.assertEqual(normalize_game_relation("My Sister"), "sister")
        self.assertEqual(normalize_game_relation("  MY   my   neighbor  "), "neighbor")
        self.assertEqual(normalize_game_relation("colleague"), "colleague")
        self.assertEqual(normalize_game_relation("Friend"), "")
        self.assertEqual(normalize_game_relation("friends"), "")
        self.assertEqual(normalize_game_relation("my friend"), "")
        self.assertEqual(normalize_game_relation("none"), "")
        self.assertEqual(normalize_game_relation("   "), "")
        self.assertEqual(normalize_game_relation(None), "")
        # Vanilla [LocalizedText ...] token passes through verbatim
        sister_tok = VANILLA_RELATIVE_PRESETS["sister"]
        self.assertEqual(normalize_game_relation(sister_tok), sister_tok)

    def test_preview_gossip_sentence(self) -> None:
        rival_preview = preview_gossip_sentence("Maren", "Alder", "rival")
        self.assertIn("Maren", rival_preview)
        self.assertIn("my rival", rival_preview)
        self.assertNotIn("my my", rival_preview)

        # Leading "my " is normalized cleanly in preview too
        my_rival_preview = preview_gossip_sentence("Maren", "Alder", "My Rival")
        self.assertEqual(my_rival_preview, rival_preview)

        # Plain friend names the villager directly (no "my friend")
        friend_preview = preview_gossip_sentence("Maren", "Clara", "")
        self.assertIn("Clara", friend_preview)
        self.assertNotIn("my ", friend_preview.lower())
        self.assertEqual(preview_gossip_sentence("Maren", "Clara", "Friend"), friend_preview)

        # LocalizedText preset renders readable English noun
        sister_preview = preview_gossip_sentence("Maren", "Clara", VANILLA_RELATIVE_PRESETS["sister"])
        self.assertIn("my sister", sister_preview)

    def test_lossless_round_trip_preserves_story_outlines_and_extra_fields(self) -> None:
        raw_relationships = [
            {
                "id": "rel-robin",
                "name": "Robin",
                "relation": "Mentor",
                "game_relation": "mentor",
                "export_to_game": True,
                "description": "Taught Maren joinery during her first winter.",
                "story": {
                    "stage": "outline",
                    "kind": "relationship",
                    "target": "Robin",
                    "desire": "Earn mutual respect",
                    "tension": "Different craft philosophies",
                    "progression": "Co-building a bridge",
                    "resolution": "Equal partners",
                    "custom_note": ["preserve me"],
                },
                "custom_meta": {"pinned": True},
            },
            {
                "id": "rel-farmer",
                "name": "A Shared Life",
                "relation": "Partner",
                "description": "Farmer romance arc.",
                "story": {
                    "stage": "idea",
                    "kind": "relationship",
                    "target": "farmer",
                    "desire": "Open up gradually",
                },
            },
            {
                "id": "rel-gus",
                "name": "Gus",
                "relation": "Friend",
                "description": "Trades soup recipes on rainy evenings.",
            },
        ]
        snapshot = copy.deepcopy(raw_relationships)
        links = parse_social_circle(raw_relationships)
        self.assertEqual(len(links), 3)
        self.assertEqual(raw_relationships, snapshot)  # Never mutates input

        # First link preserves complete story outline + extra
        self.assertEqual(links[0].name, "Robin")
        self.assertEqual(links[0].game_relation, "mentor")
        self.assertTrue(links[0].export_to_game)
        self.assertEqual(links[0].story["desire"], "Earn mutual respect")
        self.assertEqual(links[0].story["custom_note"], ["preserve me"])
        self.assertEqual(links[0].extra, {"custom_meta": {"pinned": True}})

        # Farmer arc defaults export_to_game=False automatically
        self.assertFalse(links[1].export_to_game)
        self.assertEqual(resolve_social_npc_id(links[1]), "")

        # Legacy record without game_relation/export_to_game defaults cleanly
        self.assertEqual(links[2].name, "Gus")
        self.assertEqual(links[2].game_relation, "")
        self.assertTrue(links[2].export_to_game)

        serialized = serialize_social_circle(links)
        self.assertEqual(serialized[0]["story"], raw_relationships[0]["story"])
        self.assertEqual(serialized[0]["custom_meta"], {"pinned": True})
        self.assertNotIn("story", serialized[2])
        self.assertEqual(parse_social_circle(serialized), links)

    def test_compile_friends_and_family_and_exports_predicate(self) -> None:
        links = (
            SocialLink(
                id="1",
                name="Robin",
                relation="Mentor",
                game_relation="My Mentor",
                export_to_game=True,
                description="Woodworking teacher.",
                story={"stage": "idea", "kind": "relationship", "target": "Robin"},
            ),
            SocialLink(
                id="2",
                name="Gus",
                relation="Friend",
                game_relation="Friend",
                export_to_game=True,
                description="Saloon regular.",
            ),
            SocialLink(
                id="3",
                name="Wizard",
                relation="Rival",
                game_relation="rival",
                export_to_game=False,
                description="Private note only.",
            ),
            SocialLink(
                id="4",
                name="Clara",
                relation="Sister",
                game_relation=VANILLA_RELATIVE_PRESETS["sister"],
                export_to_game=True,
                story={"stage": "idea", "kind": "relationship", "target": "{{ModId}}_Clara"},
            ),
        )
        compiled = compile_friends_and_family(links, self_npc_ids=("Maren", "{{ModId}}_Maren"))
        self.assertEqual(
            compiled,
            {
                "Robin": "mentor",
                "Gus": "",
                "{{ModId}}_Clara": VANILLA_RELATIVE_PRESETS["sister"],
            },
        )
        self.assertTrue(exports_to_friends_and_family(links[0]))
        self.assertFalse(exports_to_friends_and_family(links[2]))

        # Character-dict overload excludes self automatically
        character = {
            "internal_name": "Maren",
            "relationships": [
                {"id": "a", "name": "Maren", "relation": "Self", "export_to_game": True},
                {"id": "b", "name": "Alder", "relation": "Colleague", "game_relation": "colleague", "export_to_game": True},
            ],
        }
        self.assertEqual(compile_friends_and_family(character), {"Alder": "colleague"})

    def test_validate_social_circle_catches_duplicates_my_prefix_and_blanks(self) -> None:
        links = [
            SocialLink(id="1", name="Robin", relation="Rival", game_relation="my rival", export_to_game=True),
            SocialLink(id="2", name="robin", relation="Friend", game_relation="", export_to_game=True),
            SocialLink(id="3", name="", relation="Friend", game_relation="", export_to_game=True),
            SocialLink(id="4", name="Gus", relation="Friend", game_relation="friend", export_to_game=True),
            SocialLink(id="5", name="Maren", relation="Self", game_relation="", export_to_game=True),
            SocialLink(id="6", name="The Wizard", relation="Rival", game_relation="rival.", export_to_game=True),
            SocialLink(id="7", name="farmer", relation="Partner", game_relation="", export_to_game=True),
        ]
        issues = validate_social_circle(links, self_npc_ids=("Maren",))
        errors = [i for i in issues if i["level"] == "error"]
        warnings = [i for i in issues if i["level"] == "warning"]

        self.assertTrue(any("Duplicate social link" in e["message"] for e in errors))
        self.assertTrue(any("nonempty" in e["message"].lower() or "enter a villager" in e["message"].lower() for e in errors))
        self.assertTrue(any("cannot list themselves" in e["message"] for e in errors))
        self.assertTrue(any("not a valid Stardew NPC internal name" in e["message"] for e in errors))
        self.assertTrue(any("farmer" in e["message"].lower() for e in errors))

        self.assertTrue(any('starts with "my "' in w["message"] for w in warnings))
        self.assertTrue(any("left blank" in w["message"] for w in warnings))

    def test_validate_social_circle_punctuation_personal_and_structural_errors(self) -> None:
        links = [
            SocialLink(id="1", name="Clara", relation="Rival", game_relation="rival.", export_to_game=True),
            SocialLink(
                id="2",
                name="Inner Journey",
                relation="Self",
                game_relation="",
                export_to_game=True,
                story={"stage": "idea", "kind": "personal", "target": "farmer"},
            ),
        ]
        issues = validate_social_circle(links)
        warnings = [i for i in issues if i["level"] == "warning"]
        self.assertTrue(any("trailing punctuation" in w["message"].lower() for w in warnings))
        self.assertTrue(any("personal arcs" in w["message"].lower() for w in warnings))

        raw_bad = [{"id": "x", "name": "Alder", "game_relation": "a\x00b", "export_to_game": "yes"}]
        bad_issues = validate_social_circle(raw_bad)
        self.assertTrue(any(i["field"] == "relationships.0.game_relation" and i["level"] == "error" for i in bad_issues))
        self.assertTrue(any(i["field"] == "relationships.0.export_to_game" and i["level"] == "error" for i in bad_issues))
        self.assertEqual(compile_friends_and_family(None), {})
        self.assertEqual(validate_social_circle(None), [])


class TestPurePythonBoundary(unittest.TestCase):
    def test_zero_qt_imports_in_core_modules(self) -> None:
        forbidden = ("PySide6", "PyQt5", "PyQt6", "qtpy")
        for rel in ("meetcute_core/movies_festivals.py", "meetcute_core/social_circle.py"):
            source = (REPO_ROOT / rel).read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        for prefix in forbidden:
                            self.assertFalse(
                                alias.name.startswith(prefix),
                                f"Forbidden Qt import {alias.name} in {rel}",
                            )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    for prefix in forbidden:
                        self.assertFalse(
                            node.module.startswith(prefix),
                            f"Forbidden Qt import from {node.module} in {rel}",
                        )


if __name__ == "__main__":
    unittest.main()
