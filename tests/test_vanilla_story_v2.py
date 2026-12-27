"""Behavioral tests for v2 Stardew 1.6.15 vanilla event parser across synthetic & all 102 canonical events."""
from __future__ import annotations

from pathlib import Path
import unittest

from meetcute_core.story import (
    ActorFx,
    ChoiceAnchor,
    DialogueAnchor,
    StoryEffect,
    parse_event,
    serialize_event,
)
from meetcute_core.story_compiler import compile_event, validate_event
from meetcute_core.vanilla_story import (
    _VanillaV2Parser,
    _v2_split_delimited,
    import_vanilla_event_v2,
    parse_vanilla_event_to_v2,
)
import scripts.verify_canonical_heart_events as corpus_oracle


def _detect_stardew_events_dir() -> Path | None:
    try:
        return corpus_oracle.resolve_events_dir(None)
    except FileNotFoundError:
        return None


class VanillaStoryV2SyntheticTests(unittest.TestCase):
    def test_synthetic_multi_scene_cut_temp_branch_and_quick_question_roundtrip(self):
        events_by_loc = {
            "Beach": {
                "43/f Elliott 2500/t 500 1500/A elliottGone/U 8/G !IS_PASSIVE_FESTIVAL_TODAY SquidFest": (
                    'ocean/20 15/Elliott 20 15 2 farmer 20 17 0/skippable/'
                    'farmerEat 346/eyes 5 -4000/startJittering/stopJittering/'
                    'showFrame farmer 81 true/stopAdvancedMoves next/proceedPosition Elliott 20 14/'
                    'question null "#Honest#Gentle"/splitSpeak Elliott "Line A~Line B"/'
                    'quickQuestion #Opt1#Opt2#Opt3#Opt4#Opt5#Opt6(break)pause 200\\speak Elliott "One!"'
                    '(break)speak Elliott "Two!"\\addWorldState flag2'
                    '(break)emote Elliott 20(break)emote Elliott 32(break)emote Elliott 16(break)emote Elliott 4/'
                    'question fork0 "Board boat?#Yes#No"/fork boardBoat/'
                    'speak Elliott "Okay."/end'
                ),
                "boardBoat": (
                    'changeToTemporaryMap ElliottSea false/viewport -100 -100 true unfreeze/'
                    'fade unfade/addTemporaryActor Marcello 16 32 5 5 2 true character/'
                    'specificTemporarySprite swordswipe 5 5/temporarySprite 6 6 27 8 50/'
                    'question fork1 "Happy?#Yes#Too bold"/fork tooBold/'
                    'speak Elliott "Wonderful!"/end position 20 15'
                ),
            },
            "Temp": {
                "tooBold": 'speak Elliott "Sorry!"/money -500/addQuest 126/removeQuest 127/end dialogue Elliott "Bye."',
            },
        }
        key = next(iter(events_by_loc["Beach"]))
        script = events_by_loc["Beach"][key]
        ev, assets, stats = parse_vanilla_event_to_v2(
            "Beach", key, script, events_by_loc=events_by_loc, target_npc="Elliott", return_stats=True
        )
        self.assertEqual(stats.unexpected_raw_commands, 0)
        self.assertEqual(stats.reusable_native_pct, 100.0)
        self.assertEqual(ev.trigger.time_start, 500)
        self.assertEqual(ev.trigger.excluded_conversation_topics, ("elliottGone",))
        self.assertEqual(ev.trigger.no_festival_within_days, 8)
        self.assertEqual(ev.trigger.exclude_passive_festivals, ("SquidFest",))
        self.assertEqual(len(assets.temp_actors), 1)
        self.assertEqual(len(assets.cutscene_maps), 1)

        readiness = validate_event(ev, assets)
        self.assertNotEqual(readiness.level, "blocked", readiness.issues)

        compiled = compile_event(ev, assets)
        self.assertIn("Beach", compiled.entries_by_location)
        self.assertIn("Temp", compiled.entries_by_location)
        # Round-trip JSON serialization
        self.assertEqual(parse_event(serialize_event(ev)), ev)


class VanillaStoryV2CanonicalCorpusTests(unittest.TestCase):
    """Real Stardew Valley 1.6.15 verification across all 102 canonical primary events (168 entries)."""

    @classmethod
    def setUpClass(cls):
        cls.events_dir = _detect_stardew_events_dir()
        if cls.events_dir is not None:
            cls.events_by_loc, _ = corpus_oracle.load_english_events(cls.events_dir)
        else:
            cls.events_by_loc = {}

    def test_all_102_canonical_events_achieve_100pct_reusable_native_coverage_and_compile_cleanly(self):
        if self.events_dir is None:
            self.skipTest("Local Stardew Valley 1.6.15 installation not found.")

        seen_entries: set[tuple[str, str]] = set()
        dedup_total = dedup_native = dedup_comp = dedup_cs = dedup_unexp = 0
        unexpected_cmds: list[str] = []

        for seed in corpus_oracle.CANONICAL_SEEDS:
            key, script = corpus_oracle.find_event_entry(self.events_by_loc, seed.location, seed.event_id)

            # 1. Full transitive parse (event + all branches) -> validate -> compile -> serialize roundtrip
            ev, assets, full_stats = parse_vanilla_event_to_v2(
                seed.location,
                key,
                script,
                events_by_loc=self.events_by_loc,
                target_npc=None if seed.group_event else seed.npc,
                return_stats=True,
            )
            self.assertEqual(full_stats.unexpected_raw_commands, 0, f"{seed.npc} {seed.milestone}: {full_stats.unexpected_raw_list}")

            # Alias used by scripts/verify_canonical_heart_events.py --verify
            ev_alias, _ = import_vanilla_event_v2(
                seed.location, key, script, events_by_loc=self.events_by_loc, target_npc=None if seed.group_event else seed.npc
            )
            self.assertEqual(ev_alias.id, ev.id)

            readiness = validate_event(ev, assets)
            self.assertNotEqual(
                readiness.level,
                "blocked",
                f"{seed.npc} {seed.milestone} ({seed.location}:{seed.event_id}) blocked: {readiness.errors}",
            )

            compiled = compile_event(ev, assets)
            self.assertTrue(compiled.entries_by_location)
            self.assertEqual(parse_event(serialize_event(ev)), ev)

            # Verify zero unresolved fork/switchEvent targets, balanced quotes, no bare setSkipActions, no attachCharacterToTempSprite
            for loc, entries in compiled.entries_by_location.items():
                for ek, es in entries.items():
                    self.assertEqual(es.count('"') % 2, 0, f"Unbalanced quotes in {seed.npc} {seed.milestone} {loc}:{ek}")
                    self.assertNotIn("attachCharacterToTempSprite", es)
                    active = loc
                    is_prim = "/" in ek
                    for cname, raw, toks, _ in corpus_oracle.extract_script_commands(es, is_primary=is_prim):
                        self.assertNotEqual(raw.strip(), "setSkipActions")
                        if cname == "changeLocation" and len(toks) >= 2:
                            active = toks[1]
                        elif cname == "changeToTemporaryMap" and len(toks) >= 2:
                            active = "Temp"
                        elif cname in ("fork", "switchEvent") and len(toks) >= 2:
                            target = toks[-1] if cname == "fork" else toks[1]
                            self.assertIn(
                                target,
                                compiled.entries_by_location.get(active, {}),
                                f"Unresolved compiled {raw} in {seed.npc} {seed.milestone} active_loc={active}",
                            )

            # 2. Exact deduplicated per-entry command count across all 168 unique entries
            queue = [(seed.location, seed.event_id, key, script, True)]
            seen_entries.add((seed.location, seed.event_id))
            while queue:
                loc, eid, k, sc, is_prim = queue.pop(0)
                v_cmds = corpus_oracle.extract_script_commands(sc, is_primary=is_prim)
                parser = _VanillaV2Parser(loc, k, sc, events_by_loc=self.events_by_loc, include_branches=False)
                if is_prim:
                    _, _, st = parser.parse()
                else:
                    parser._parse_command_stream(_v2_split_delimited(sc, "/"), active_loc=loc, positions={})
                    st = parser.stats
                self.assertEqual(st.total_commands, len(v_cmds), f"Command count mismatch on {loc}:{eid}")
                dedup_total += st.total_commands
                dedup_native += st.native_commands
                dedup_comp += st.compiler_managed_commands
                dedup_cs += st.csharp_oneoff_commands
                dedup_unexp += st.unexpected_raw_commands
                unexpected_cmds.extend(st.unexpected_raw_list)

                active = loc
                for cname, _raw, toks, _ in v_cmds:
                    if cname == "changeLocation" and len(toks) >= 2:
                        active = toks[1]
                    elif cname == "changeToTemporaryMap" and len(toks) >= 2:
                        active = "Temp"
                    elif cname in ("fork", "switchEvent") and len(toks) >= 2:
                        t = toks[-1] if cname == "fork" else toks[1]
                        if t in self.events_by_loc.get(active, {}) and (active, t) not in seen_entries:
                            seen_entries.add((active, t))
                            tk, tv = corpus_oracle.find_event_entry(self.events_by_loc, active, t)
                            queue.append((active, t, tk, tv, False))
                    elif (cname, toks[1] if len(toks) > 1 else "") in corpus_oracle.HARDCODED_BRANCH_DISPATCH:
                        dloc, dtargets = corpus_oracle.HARDCODED_BRANCH_DISPATCH[(cname, toks[1])]
                        for t in dtargets:
                            if (dloc, t) not in seen_entries:
                                seen_entries.add((dloc, t))
                                tk, tv = corpus_oracle.find_event_entry(self.events_by_loc, dloc, t)
                                queue.append((dloc, t, tk, tv, False))

        self.assertEqual(len(seen_entries), 168)
        self.assertEqual(dedup_total, 9475)
        self.assertEqual(dedup_cs, 171)
        self.assertEqual(dedup_unexp, 0, unexpected_cmds)
        reusable = dedup_total - dedup_cs
        self.assertEqual(reusable, 9304)
        self.assertEqual(dedup_native + dedup_comp, 9304)

    def test_iconic_canonical_events_preserve_distinctive_features(self):
        if self.events_dir is None:
            self.skipTest("Local Stardew Valley 1.6.15 installation not found.")

        # Elliott 10h: Beach -> Temp branch routing
        ek, es = corpus_oracle.find_event_entry(self.events_by_loc, "Beach", "43")
        ev_ell, assets_ell = parse_vanilla_event_to_v2("Beach", ek, es, events_by_loc=self.events_by_loc, target_npc="Elliott")
        ce_ell = compile_event(ev_ell, assets_ell)
        self.assertIn("Beach", ce_ell.entries_by_location)
        self.assertIn("Temp", ce_ell.entries_by_location)

        # Harvey 14h: 6-option and 7-option quickQuestion with ordered beats
        hk, hs = corpus_oracle.find_event_entry(self.events_by_loc, "FarmHouse", "3917626")
        ev_harv, _ = parse_vanilla_event_to_v2("FarmHouse", hk, hs, events_by_loc=self.events_by_loc, target_npc="Harvey")
        qq_counts = sorted(
            len(b.anchor.quick_options)
            for cut in ev_harv.scenes
            for b in cut.beats
            if isinstance(b.anchor, ChoiceAnchor) and b.anchor.mode == "quick_reply"
        )
        self.assertEqual(qq_counts, [6, 7])

        # Leah 8h: 27-actor town crowd (within MAX_ACTORS_PER_CUT=40)
        lk, ls = corpus_oracle.find_event_entry(self.events_by_loc, "Town", "53")
        ev_leah, _ = parse_vanilla_event_to_v2("Town", lk, ls, events_by_loc=self.events_by_loc, target_npc="Leah")
        self.assertEqual(len(ev_leah.scenes[0].actors), 27)

        # Shane 7h Pt 1: non-250 friendship point threshold (1700)
        sk, ss = corpus_oracle.find_event_entry(self.events_by_loc, "AnimalShop", "3910974")
        ev_shane, _ = parse_vanilla_event_to_v2("AnimalShop", sk, ss, events_by_loc=self.events_by_loc, target_npc="Shane")
        self.assertEqual(ev_shane.trigger.min_friendship_points, 1700)


if __name__ == "__main__":
    unittest.main()
