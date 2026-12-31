#!/usr/bin/env python3
"""Tests for bin/fvcorrect.py: correction detection, suggestion policy and
the edit-observation state machine.

No AT-SPI bus and no real dictionary are involved: text changes are fed
straight into the watcher the way the AT-SPI callback would feed them, and the
policy state lives in a temporary directory.

Run: python3 -m unittest discover -s tests -v
"""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FV_CORRECT = os.path.join(ROOT, "bin", "fvcorrect.py")

_spec = importlib.util.spec_from_file_location("fvcorrect", FV_CORRECT)
fv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fv)


class DetectorTests(unittest.TestCase):
    def test_text_change_finds_the_edit_region(self):
        change = fv.text_change("Ich habe Wlet gesagt", "Ich habe Welt gesagt")
        self.assertEqual((change.old_start, change.old_len, change.new_start, change.new_len), (10, 2, 10, 2))
        self.assertIsNone(fv.text_change("gleich", "gleich"))

    def test_candidate_inside_inserted_range(self):
        found = fv.candidate("Ich habe Wlet gesagt", "Ich habe Welt gesagt", (9, 4))
        self.assertEqual(found, {"heard": "Wlet", "corrected": "Welt"})

    def test_candidate_allows_punctuation_around_the_word(self):
        found = fv.candidate("Sag Wlet.", "Sag Welt.", (4, 5))
        self.assertEqual(found, {"heard": "Wlet", "corrected": "Welt"})

    def test_correction_outside_inserted_range_is_ignored(self):
        self.assertIsNone(fv.candidate("Ich habe Wlet gesagt", "Ich habe Welt gesagt", (0, 4)))
        self.assertIsNone(fv.candidate("Wlet ist da", "Welt ist da", (10, 4)))
        # A deletion that reaches past the inserted range is not a candidate.
        self.assertIsNone(fv.candidate("Ich habe Wlet gesagt", "Ich habe Welt", (9, 4)))

    def test_change_starting_before_inserted_range_is_ignored(self):
        self.assertIsNone(fv.candidate("Toll Wlet", "Toll Welt", (0, 4)))
        # Expanding the token past the inserted range's left edge fails too:
        # the hyphen is not a boundary, so the token starts before the range.
        self.assertIsNone(fv.candidate("a-Wlet", "a-Welt", (2, 4)))

    def test_phrase_corrections_are_candidates(self):
        # A phrase or sentence rewrite inside the dictation can be adopted too;
        # FluidVoice custom words accept multi-word entries up to 128 chars.
        self.assertEqual(fv.candidate("Guten Morgen", "Hallo Welt", (0, 12)),
                         {"heard": "Guten Morgen", "corrected": "Hallo Welt"})
        self.assertEqual(fv.candidate("Sag Guten Morgen.", "Sag Hallo Welt.", (4, 13)),
                         {"heard": "Guten Morgen", "corrected": "Hallo Welt"})
        # A one-word change inside a longer dictation stays a single-word pair.
        self.assertEqual(fv.candidate("Guten Morgen Welt", "Guten Abend Welt", (6, 13)),
                         {"heard": "Morgen", "corrected": "Abend"})

    def test_phrase_candidates_use_the_dictionary_length_limit(self):
        self.assertEqual(fv.candidate("a" * 128, "b" * 128, (0, 128)),
                         {"heard": "a" * 128, "corrected": "b" * 128})
        self.assertIsNone(fv.candidate("a" * 129, "b" * 129, (0, 129)))

    def test_short_or_nonword_edits_are_not_candidates(self):
        self.assertIsNone(fv.candidate("Ich habe W", "Ich habe Welt", (9, 5)))
        self.assertIsNone(fv.candidate("Ich habe 12", "Ich habe 13", (9, 2)))
        self.assertIsNone(fv.candidate("Ich habe Wlet", "Ich habe Wlet!", (9, 4)))

    def test_case_only_fix_is_a_meaningful_correction(self):
        self.assertEqual(fv.candidate("Sag welt", "Sag Welt", (4, 4)), {"heard": "welt", "corrected": "Welt"})

    def test_diacritic_fix_is_a_candidate(self):
        self.assertEqual(fv.candidate("Sag Uber", "Sag Über", (4, 4)), {"heard": "Uber", "corrected": "Über"})

    def test_edit_policy_rejects_english_inflections(self):
        for heard, corrected in (
            ("cat", "cats"), ("cat", "cat's"), ("cat", "cat’s"),
            ("box", "boxes"), ("city", "cities"), ("make", "making"),
            ("walk", "walked"), ("walk", "walking"),
        ):
            self.assertFalse(fv.edit_policy_allows(heard, corrected), "%s -> %s" % (heard, corrected))

    def test_edit_policy_keeps_spelling_repairs_and_short_names(self):
        for heard, corrected in (("Wlet", "Welt"), ("jon", "john"), ("Jo", "Jos"), ("Wort", "Wörter")):
            self.assertTrue(fv.edit_policy_allows(heard, corrected), "%s -> %s" % (heard, corrected))

    def test_edit_policy_allows_phrase_rewrites(self):
        # The English inflection rule is about one word; phrase rewrites are
        # judged by is_meaningful_correction.
        for heard, corrected in (("Guten Morgen", "Hallo Welt"), ("Wlet", "Hallo Welt"),
                                 ("Guten Morgen", "Welt")):
            self.assertTrue(fv.edit_policy_allows(heard, corrected), "%s -> %s" % (heard, corrected))

    def test_change_continues_candidate(self):
        change = fv.Change(6, 1, 6, 1)
        # A deletion inside the corrected token continues it.
        self.assertTrue(fv.change_continues_candidate(change, "Hallo Welt", (6, 4)))
        # Typing a letter directly after the token continues it; a space does not.
        insert_at_end = fv.Change(10, 0, 10, 1)
        self.assertTrue(fv.change_continues_candidate(insert_at_end, "Hallo Welten", (6, 4)))
        insert_space = fv.Change(10, 0, 10, 1)
        self.assertFalse(fv.change_continues_candidate(insert_space, "Hallo Welt ", (6, 4)))


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.directory.name, "state.json")
        self.candidate = {"heard": "Wlet", "corrected": "Welt"}

    def tearDown(self):
        self.directory.cleanup()

    def policy(self, **kwargs):
        return fv.SuggestionPolicy(self.path, fv.PolicyConfig(**kwargs))

    def test_first_correction_asks_and_is_recorded(self):
        policy = self.policy()
        self.assertTrue(policy.should_show(self.candidate, now=1000.0))
        policy.mark_shown(self.candidate, now=1000.0)
        self.assertEqual(policy.session_ignore_count, 0)
        with open(self.path, encoding="utf-8") as handle:
            stored = json.load(handle)
        key = fv.normalize_phrase("Wlet") + "\x1f" + fv.normalize_phrase("Welt")
        self.assertEqual(stored["records"][key]["heard"], "Wlet")
        self.assertEqual(stored["records"][key]["corrected"], "Welt")
        self.assertEqual(stored["records"][key]["occurrences"], [1000.0])
        self.assertEqual(stored["records"][key]["last_shown_at"], 1000.0)

    def test_required_occurrences_can_count_other_heard_forms(self):
        policy = self.policy(required_occurrences=2)
        first = {"heard": "Wlet", "corrected": "Welt"}
        second = {"heard": "Wlte", "corrected": "Welt"}
        self.assertFalse(policy.should_show(first, now=1000.0))
        self.assertTrue(policy.should_show(second, now=1001.0))
        # The occurrence window drops old corrections.
        later = 1001.0 + 7 * 24 * 3600 + 1
        self.assertFalse(policy.should_show(first, now=later))
        self.assertTrue(policy.should_show(second, now=later + 1))

    def test_accepted_and_ignored_pairs_never_ask_again(self):
        for outcome in ("accepted", "ignored"):
            path = os.path.join(self.directory.name, outcome + ".json")
            policy = fv.SuggestionPolicy(path)
            self.assertTrue(policy.should_show(self.candidate, now=1000.0))
            policy.record(outcome, self.candidate, now=1000.0)
            reloaded = fv.SuggestionPolicy(path)
            self.assertFalse(reloaded.should_show(self.candidate, now=10000.0))

    def test_dismissed_pair_cools_down_and_caps_session_ignores(self):
        policy = self.policy(dismissed_cooldown_sec=50.0, max_session_ignores=2)
        self.assertTrue(policy.should_show(self.candidate, now=1000.0))
        policy.record("dismissed", self.candidate, now=1000.0)
        self.assertEqual(policy.session_ignore_count, 1)
        self.assertFalse(policy.should_show(self.candidate, now=1030.0))
        self.assertTrue(policy.should_show(self.candidate, now=1051.0))
        policy.record("dismissed", self.candidate, now=1051.0)
        self.assertEqual(policy.session_ignore_count, 2)
        # The session cap stops even a different pair from asking again.
        other = {"heard": "Haus", "corrected": "Maus"}
        self.assertFalse(policy.should_show(other, now=2000.0))
        # A fresh watcher process starts with a fresh session count, while the
        # persisted cooldown still holds for the dismissed pair.
        restarted = self.policy(dismissed_cooldown_sec=50.0, max_session_ignores=2)
        self.assertFalse(restarted.should_show(self.candidate, now=1100.5))
        self.assertTrue(restarted.should_show(other, now=2000.0))

    def test_retention_and_stored_pair_cap(self):
        policy = self.policy(retention_sec=100.0, max_stored_pairs=2)
        pairs = [
            {"heard": "Aa", "corrected": "Ab"},
            {"heard": "Ba", "corrected": "Bb"},
            {"heard": "Ca", "corrected": "Cb"},
        ]
        policy.should_show(pairs[0], now=1000.0)
        policy.mark_shown(pairs[0], now=1000.0)
        policy.should_show(pairs[1], now=1001.0)
        policy.mark_shown(pairs[1], now=1001.0)
        policy.should_show(pairs[2], now=1002.0)
        policy.mark_shown(pairs[2], now=1002.0)
        # The cap is applied on the next prune, before the new pair is added,
        # so the oldest pair is dropped and the newest three remain.
        policy.should_show({"heard": "Da", "corrected": "Db"}, now=5000.0)
        keys = {record["heard"] for record in policy.records.values()}
        self.assertEqual(keys, {"Da"})

    def test_case_and_diacritics_normalize_the_pair(self):
        policy = self.policy()
        first = {"heard": u"über", "corrected": u"Über"}
        self.assertTrue(policy.should_show(first, now=1000.0))
        policy.record("accepted", first, now=1000.0)
        self.assertFalse(policy.should_show({"heard": "Uber", "corrected": "uber"}, now=1001.0))

    def test_corrupt_state_file_is_treated_as_empty(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        policy = self.policy()
        self.assertTrue(policy.should_show(self.candidate, now=1000.0))


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.state_path = os.path.join(self.directory.name, "state.json")
        self.policy = fv.SuggestionPolicy(self.state_path)
        self.now = 100_000
        self.watcher = fv.CorrectionWatcher(
            self.policy,
            inactivity_ms=3000,
            completion_ms=1000,
            observe_seconds=30,
        )
        self.key = "42:/org/a11y/atspi/accessible/7"

    def tearDown(self):
        self.directory.cleanup()

    def deliver(self, text, offset=None, chunks=None):
        """Feed the insertion events of one dictation and its outcome."""
        offset = len("Davor. ") if offset is None else offset
        if chunks is None:
            chunks = [text]
        position = offset
        for index, chunk in enumerate(chunks):
            full = "Davor. " + ("".join(chunks[:index + 1])) + " Danach."
            self.watcher.handle_insert(self.now, self.key, position, len(chunk), chunk, full)
            position += len(chunk)
            self.now += 5
        self.watcher.handle_outcome(self.now, {
            "outcome": "ok",
            "session_started_at_ms": self.now - 1000,
            "chars": len(text),
            "at_ms": self.now,
        })
        self.now += 20
        return "Davor. " + text + " Danach."

    def edit(self, before, after, step=100):
        self.watcher.handle_delete(self.now, self.key, after)
        self.now += step
        self.assertIsNotNone(before)

    def advance(self, milliseconds):
        self.now += milliseconds
        return self.watcher.tick(self.now)

    def test_edit_inside_dictation_becomes_a_suggestion_after_inactivity(self):
        self.deliver("Das ist Wlet.")
        self.watcher.handle_delete(self.now, self.key, "Davor. Das ist . Danach.")
        self.now += 50
        self.watcher.handle_insert(self.now, self.key, 17, 4, "Welt", "Davor. Das ist Welt. Danach.")
        self.now += 40
        # Still typing: no suggestion at the completion delay.
        self.assertIsNone(self.advance(1000))
        suggestion = self.advance(2500)
        self.assertIsNotNone(suggestion)
        self.assertEqual(suggestion["type"], "suggestion")
        self.assertEqual(suggestion["heard"], "Wlet")
        self.assertEqual(suggestion["corrected"], "Welt")
        self.assertTrue(suggestion["id"])
        # Evaluating also ends the observation session.
        self.assertIsNone(self.advance(5000))

    def test_whole_word_replacement_in_one_delete_insert_pair(self):
        self.deliver("Ich sage Wlet jetzt")
        # GTK reports delete and insert with the final text already visible.
        self.watcher.handle_delete(self.now, self.key, "Davor. Ich sage Welt jetzt Danach.")
        self.now += 30
        self.watcher.handle_insert(self.now, self.key, 16, 4, "Welt", "Davor. Ich sage Welt jetzt Danach.")
        self.assertIsNone(self.advance(2969))
        suggestion = self.advance(2)
        self.assertEqual(suggestion["heard"], "Wlet")
        self.assertEqual(suggestion["corrected"], "Welt")

    def test_submitting_and_clearing_the_field_still_offers_the_correction(self):
        self.deliver("Das ist Wlet.")
        self.watcher.handle_delete(self.now, self.key, "Davor. Das ist . Danach.")
        self.now += 50
        self.watcher.handle_insert(self.now, self.key, 17, 4, "Welt", "Davor. Das ist Welt. Danach.")
        self.now += 40
        # Sending the message clears the composer before the completion pause.
        self.watcher.handle_delete(self.now, self.key, "")
        self.now += 40
        # Typing the next message must not erase the captured correction.
        self.watcher.handle_insert(self.now, self.key, 0, 5, "Hallo", "Hallo")
        self.assertIsNone(self.advance(900))
        suggestion = self.advance(100)
        self.assertIsNotNone(suggestion)
        self.assertEqual(suggestion["heard"], "Wlet")
        self.assertEqual(suggestion["corrected"], "Welt")
        self.assertIsNone(self.advance(5000))

    def test_phrase_correction_inside_dictation_is_a_suggestion(self):
        self.deliver("Guten Morgen alle")
        self.watcher.handle_delete(self.now, self.key, "Davor. Hallo Welt alle Danach.")
        self.assertIsNone(self.advance(2999))
        suggestion = self.advance(2)
        self.assertIsNotNone(suggestion)
        self.assertEqual(suggestion["heard"], "Guten Morgen")
        self.assertEqual(suggestion["corrected"], "Hallo Welt")

    def test_typing_after_the_inserted_range_does_not_trigger(self):
        self.deliver("Ich sage Wlet")
        self.watcher.handle_insert(self.now, self.key, 0, 1, "X", "XDavor. Ich sage Wlet Danach.")
        self.watcher.handle_delete(self.now + 10, self.key, "Davor. Ich sage Wlet Danach. X")
        self.assertIsNone(self.advance(5000))

    def test_editing_outside_the_dictation_is_ignored(self):
        self.deliver("Ich sage Wlet")
        # Change "Danach" after the inserted range.
        full = "Davor. Ich sage Wlet Danach!"
        self.watcher.handle_insert(self.now, self.key, len(full) - 1, 1, "!", full)
        self.assertIsNone(self.advance(5000))

    def test_typing_before_the_inserted_range_shifts_it_and_still_detects(self):
        self.deliver("Ich sage Wlet")
        # Insert two characters in front of the whole dictation.
        full = "Yo Davor. Ich sage Wlet Danach."
        self.watcher.handle_insert(self.now, self.key, 0, 3, "Yo ", full)
        self.now += 20
        after_shift = "Yo Davor. Ich sage Welt Danach."
        self.watcher.handle_delete(self.now, self.key, after_shift)
        self.assertIsNone(self.advance(2999))
        suggestion = self.advance(2)
        # inserted range moved right by 3, so the edit at 19 lies inside it.
        self.assertIsNotNone(suggestion)
        self.assertEqual(suggestion["corrected"], "Welt")

    def test_insertion_that_arrives_after_the_outcome_still_matches(self):
        self.watcher.handle_outcome(self.now, {
            "outcome": "ok", "session_started_at_ms": 1, "chars": 10, "at_ms": self.now,
        })
        self.now += 200
        self.watcher.handle_insert(self.now, self.key, 0, 10, "Hallo Wlet", "Hallo Wlet")
        self.now += 10
        self.watcher.handle_delete(self.now, self.key, "Hallo Welt")
        self.assertIsNone(self.advance(2999))
        suggestion = self.advance(2)
        self.assertIsNotNone(suggestion)
        self.assertEqual(suggestion["heard"], "Wlet")

    def test_typed_chunks_need_the_full_character_count(self):
        self.watcher.handle_outcome(self.now, {
            "outcome": "ok", "session_started_at_ms": 1, "chars": 10, "at_ms": self.now,
        })
        self.watcher.handle_insert(self.now + 1, self.key, 0, 5, "Hallo", "Hallo")
        # Only five of ten characters arrived: no session yet.
        self.assertIsNone(self.watcher.session)
        self.watcher.handle_insert(self.now + 2, self.key, 5, 5, " Wlet", "Hallo Wlet")
        self.assertIsNotNone(self.watcher.session)
        self.assertEqual(self.watcher.session.inserted_range, [0, 10])

    def test_mismatched_character_count_does_not_start_an_observation(self):
        self.watcher.handle_insert(self.now, self.key, 0, 5, "Hallo", "Hallo")
        self.watcher.handle_outcome(self.now + 1, {
            "outcome": "ok", "session_started_at_ms": 1, "chars": 10, "at_ms": self.now,
        })
        self.assertIsNone(self.watcher.session)
        self.assertIsNone(self.advance(3500))

    def test_outcome_without_delivered_text_is_ignored(self):
        self.watcher.handle_outcome(self.now, {
            "outcome": "no_speech", "session_started_at_ms": 1, "chars": 0, "at_ms": self.now,
        })
        self.assertIsNone(self.watcher.pending_outcome)

    def test_new_dictation_replaces_the_previous_observation(self):
        self.deliver("Ich sage Wlet")
        first = self.watcher.session
        self.assertIsNotNone(first)
        self.watcher.handle_insert(self.now + 100, self.key, 0, 5, "Neu: ", "Neu: Davor. Ich sage Wlet Danach.")
        self.now += 200
        self.watcher.handle_insert(self.now, self.key, 5, 4, "Haus", "Neu: Haus Davor. Ich sage Wlet Danach.")
        self.now += 10
        self.watcher.handle_outcome(self.now, {
            "outcome": "ok", "session_started_at_ms": 2, "chars": 4, "at_ms": self.now,
        })
        self.assertIsNot(self.watcher.session, first)
        self.assertEqual(self.watcher.session.inserted_range, [5, 4])

    def test_decision_accepted_suppresses_the_pair(self):
        self.deliver("Ich sage Wlet")
        self.watcher.handle_delete(self.now, self.key, "Davor. Ich sage Welt Danach.")
        self.assertIsNone(self.advance(2999))
        suggestion = self.advance(2)
        self.assertIsNotNone(suggestion)
        self.assertTrue(self.watcher.apply_decision(suggestion["id"], "accepted", self.now + 300))
        self.assertFalse(self.watcher.apply_decision(suggestion["id"], "accepted", self.now + 400))
        # Same pair again in a fresh watcher: no second prompt.
        policy = fv.SuggestionPolicy(self.state_path)
        watcher = fv.CorrectionWatcher(policy, inactivity_ms=3000, completion_ms=1000, observe_seconds=30)
        watcher.handle_insert(1000, self.key, 0, 14, "Ich sage Wlet", "Ich sage Wlet")
        watcher.handle_outcome(1010, {"outcome": "ok", "session_started_at_ms": 1, "chars": 14, "at_ms": 1010})
        watcher.handle_delete(1100, self.key, "Ich sage Welt")
        self.assertIsNone(watcher.tick(5000))

    def test_observation_expires_after_thirty_seconds(self):
        self.deliver("Ich sage Wlet")
        self.watcher.handle_delete(self.now, self.key, "Davor. Ich sage Welt Danach.")
        # The pending evaluation would be due after 3s, but the observation
        # deadline passes first only when the edit arrived too late.
        self.assertIsNone(self.advance(30000))
        self.assertIsNone(self.watcher.session)

    def test_edits_from_another_text_object_are_ignored(self):
        self.deliver("Ich sage Wlet")
        other = "99:/org/a11y/atspi/accessible/8"
        self.watcher.handle_delete(self.now, other, "Anderes Feld")
        self.assertIsNone(self.advance(5000))

    def test_delete_overlapping_the_boundary_cancels_observation(self):
        self.deliver("Ich sage Wlet")
        # A deletion that starts before the inserted range and ends inside it
        # destroys the context and must not be read as a correction.
        self.watcher.handle_delete(self.now, self.key, "Danach.")
        self.assertIsNone(self.watcher.session)
        self.assertIsNone(self.advance(5000))


class RuntimeHelperTests(unittest.TestCase):
    def test_parse_decision_line(self):
        self.assertEqual(
            fv.parse_decision_line('{"type":"decision","id":"abc","outcome":"accepted"}'),
            ("abc", "accepted"),
        )
        self.assertIsNone(fv.parse_decision_line(""))
        self.assertIsNone(fv.parse_decision_line("not json"))
        self.assertIsNone(fv.parse_decision_line('{"type":"other","id":"abc","outcome":"accepted"}'))
        self.assertIsNone(fv.parse_decision_line('{"type":"decision","id":"abc","outcome":"later"}'))
        self.assertIsNone(fv.parse_decision_line('{"type":"decision","id":"","outcome":"ignored"}'))

    def test_outcome_poller_primes_and_reports_only_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "outcome.json")
            poller = fv.OutcomePoller(path)
            self.assertIsNone(poller.read(1000))
            payload = {"outcome": "ok", "session_started_at_ms": 1, "chars": 4, "at_ms": 100}
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            # The first successful read primes the signature: an outcome from
            # before the watcher started is not a new dictation.
            self.assertIsNone(poller.read(2000))
            self.assertIsNone(poller.read(2100))
            payload["at_ms"] = 200
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            found = poller.read(2200)
            self.assertEqual(found["payload"]["at_ms"], 200)
            self.assertEqual(found["now_ms"], 2200)
            self.assertIsNone(poller.read(2300))

    def test_source_key_uses_path_and_falls_back_to_id(self):
        class Source:
            path = "/org/a11y/atspi/accessible/4"

            def get_process_id(self):
                return 12

            def get_id(self):
                return 99

        class NoPath:
            path = ""

            def get_process_id(self):
                return 12

            def get_id(self):
                return 99

        self.assertEqual(fv.source_key(Source()), "12:/org/a11y/atspi/accessible/4")
        self.assertEqual(fv.source_key(NoPath()), "12:99")

    def test_normalize_phrase_folds_case_diacritics_and_spaces(self):
        self.assertEqual(fv.normalize_phrase("  Über  WORT "), fv.normalize_phrase("uber wort"))

    def test_prime_accessible_walks_lazy_tree_without_reading_names_or_text(self):
        class Node:
            def __init__(self, children=None):
                self.children = children or []
                self.child_count_calls = 0

            def get_child_count(self):
                self.child_count_calls += 1
                return len(self.children)

            def get_child_at_index(self, index):
                if 0 <= index < len(self.children):
                    return self.children[index]
                return None

            def get_name(self):
                raise AssertionError("priming must not read accessible names")

            def get_text(self, *args):
                raise AssertionError("priming must not read field text")

        leaf = Node()
        root = Node([Node([leaf]), Node()])
        self.assertEqual(fv.prime_accessible(root), 4)
        self.assertEqual(leaf.child_count_calls, 1)

    def test_prime_accessible_wakes_top_level_frames_before_reading_them(self):
        class Frame:
            def __init__(self):
                self.woken = False
                self.calls = []
                self.leaf = Leaf()

            def get_attributes(self):
                self.calls.append("wake")
                self.woken = True
                return {"toolkit": "chromium"}

            def get_child_count(self):
                self.calls.append("count")
                return 1 if self.woken else 0

            def get_child_at_index(self, index):
                return self.leaf if self.woken and index == 0 else None

            def get_name(self):
                raise AssertionError("priming must not read accessible names")

        class Leaf:
            def get_child_count(self):
                return 0

            def get_attributes(self):
                raise AssertionError("priming only wakes applications and frames")

        class App:
            def __init__(self):
                self.frame = Frame()

            def get_child_count(self):
                return 1

            def get_child_at_index(self, index):
                return self.frame if index == 0 else None

        app = App()
        self.assertEqual(fv.prime_accessible(app), 3)
        self.assertTrue(app.frame.woken)
        self.assertEqual(app.frame.calls[0], "wake")

    def test_prime_accessible_respects_budget_and_survives_failures(self):
        class BadCount:
            def get_child_count(self):
                raise RuntimeError("gone")

        class Flaky:
            def get_child_count(self):
                return 2

            def get_child_at_index(self, index):
                if index == 0:
                    raise RuntimeError("stale")
                return BadCount()

        self.assertEqual(fv.prime_accessible(Flaky()), 2)

        class Leaf:
            def get_child_count(self):
                return 0

        class Flat:
            def get_child_count(self):
                return 10

            def get_child_at_index(self, index):
                return Leaf() if 0 <= index < 10 else None

        self.assertEqual(fv.prime_accessible(Flat(), {"nodes": 4}), 4)

    def test_announced_child_prefers_event_data_and_falls_back_to_source_index(self):
        class AnyData:
            def get_child_count(self):
                return 0

        class Event:
            any_data = AnyData()

        self.assertIs(fv.announced_child(Event()), Event.any_data)

        class Source:
            def get_child_at_index(self, index):
                if index == 2:
                    return "child-two"
                raise RuntimeError("bad index")

        class IndexEvent:
            any_data = ""
            source = Source()
            sender = None
            detail1 = 2

        self.assertEqual(fv.announced_child(IndexEvent()), "child-two")
        IndexEvent.detail1 = 9
        self.assertIsNone(fv.announced_child(IndexEvent()))


class SubprocessIntegrationTests(unittest.TestCase):
    """Drive bin/fvcorrect.py end to end with a scripted fake AT-SPI runtime."""

    script = [
        {"at_ms": 30, "kind": "event", "event": "insert", "pid": 7,
         "path": "/org/a11y/atspi/accessible/5", "offset": 0, "length": 10,
         "data": "Hallo Wlet", "text": "Hallo Wlet"},
        {"at_ms": 40, "kind": "outcome", "payload": {
            "outcome": "ok", "session_started_at_ms": 123, "chars": 10}},
        {"at_ms": 120, "kind": "event", "event": "delete", "pid": 7,
         "path": "/org/a11y/atspi/accessible/5", "offset": 6, "length": 4,
         "data": "Wlet", "text": "Hallo Welt"},
        {"at_ms": 130, "kind": "event", "event": "insert", "pid": 7,
         "path": "/org/a11y/atspi/accessible/5", "offset": 6, "length": 4,
         "data": "Welt", "text": "Hallo Welt"},
    ]

    def run_case(self, extra_env=None, script=None):
        import select
        import subprocess
        import time

        with tempfile.TemporaryDirectory() as directory:
            script_path = os.path.join(directory, "script.json")
            outcome_path = os.path.join(directory, "outcome.json")
            state_path = os.path.join(directory, "state.json")
            with open(script_path, "w", encoding="utf-8") as handle:
                json.dump(self.script if script is None else script, handle)
            env = dict(os.environ)
            env["PYTHONPATH"] = os.path.join(ROOT, "tests", "fake_gi") + os.pathsep + env.get("PYTHONPATH", "")
            env["FAKE_ATSPI_SCRIPT"] = script_path
            env["FAKE_OUTCOME_PATH"] = outcome_path
            env.update(extra_env or {})
            process = subprocess.Popen(
                [sys.executable, FV_CORRECT, "--outcome", outcome_path, "--state", state_path,
                 "--inactivity-ms", "200", "--completion-ms", "80", "--observe-seconds", "5", "--debug"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=env,
            )
            try:
                # The suggestion arrives as one JSON line on stdout.
                line = ""
                deadline = time.time() + 5
                while time.time() < deadline:
                    ready, _, _ = select.select([process.stdout], [], [], 0.1)
                    if ready:
                        line = process.stdout.readline()
                        if line:
                            break
                if not line:
                    process.kill()
                    _out, errors = process.communicate(timeout=2)
                    return None, {}, errors
                suggestion = json.loads(line)
                process.stdin.write(json.dumps({
                    "type": "decision", "id": suggestion["id"], "outcome": "accepted",
                }) + "\n")
                process.stdin.flush()

                stored = {}
                deadline = time.time() + 3
                accepted = False
                while time.time() < deadline:
                    try:
                        with open(state_path, encoding="utf-8") as handle:
                            stored = json.load(handle)
                    except (OSError, ValueError):
                        stored = {}
                    records = stored.get("records", {})
                    if records and all(record.get("is_accepted") for record in records.values()):
                        accepted = True
                        break
                    time.sleep(0.02)
                if not accepted:
                    process.kill()
                    _out, errors = process.communicate(timeout=2)
                    return suggestion, stored, errors + "\nthe accepted decision did not reach the state file"
                # Closing stdin ends the watcher cleanly, like Quickshell exiting.
                process.stdin.close()
                exit_code = process.wait(timeout=5)
                errors = process.stderr.read()
                if exit_code != 0:
                    return suggestion, stored, errors + "\nexit code %s" % exit_code
                return suggestion, stored, errors
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                process.stderr.close()
                process.stdout.close()

    def test_watcher_emits_suggestion_and_reads_a_decision_from_stdin(self):
        suggestion, stored, errors = self.run_case()
        self.assertIsNotNone(suggestion, "the watcher produced no suggestion line; stderr: %s" % errors[-1000:])
        self.assertEqual(suggestion["type"], "suggestion")
        self.assertEqual(suggestion["heard"], "Wlet")
        self.assertEqual(suggestion["corrected"], "Welt")
        self.assertTrue(suggestion["id"])
        records = stored.get("records", {})
        self.assertTrue(records and all(record.get("is_accepted") for record in records.values()))
        for record in records.values():
            self.assertNotIn("Hallo", json.dumps(record))

    lazy_script = [
        {"at_ms": 100, "kind": "event", "event": "insert", "pid": 7,
         "path": "/org/a11y/atspi/accessible/5", "offset": 0, "length": 10,
         "data": "Hallo Wlet", "text": "Hallo Wlet"},
        {"at_ms": 110, "kind": "outcome", "payload": {
            "outcome": "ok", "session_started_at_ms": 123, "chars": 10}},
        {"at_ms": 300, "kind": "event", "event": "delete", "pid": 7,
         "path": "/org/a11y/atspi/accessible/5", "offset": 6, "length": 4,
         "data": "Wlet", "text": "Hallo Welt"},
        {"at_ms": 310, "kind": "event", "event": "insert", "pid": 7,
         "path": "/org/a11y/atspi/accessible/5", "offset": 6, "length": 4,
         "data": "Welt", "text": "Hallo Welt"},
    ]

    def test_watcher_wakes_a_chromium_like_tree_via_get_attributes(self):
        suggestion, stored, errors = self.run_case(
            {"FAKE_ATSPI_WAKE": "1"},
            script=self.lazy_script)
        self.assertIsNotNone(
            suggestion, "the Chromium-like frame was not woken; stderr: %s" % errors[-1000:])
        self.assertEqual((suggestion["heard"], suggestion["corrected"]), ("Wlet", "Welt"))
        records = stored.get("records", {})
        self.assertTrue(records and all(record.get("is_accepted") for record in records.values()))

    def test_watcher_primes_an_already_open_gtk_application(self):
        suggestion, stored, errors = self.run_case(
            {"FAKE_ATSPI_LAZY": "1", "FAKE_ATSPI_LAZY_INITIAL": "1"},
            script=self.lazy_script)
        self.assertIsNotNone(
            suggestion, "the lazy GTK tree was not primed at startup; stderr: %s" % errors[-1000:])
        self.assertEqual((suggestion["heard"], suggestion["corrected"]), ("Wlet", "Welt"))
        records = stored.get("records", {})
        self.assertTrue(records and all(record.get("is_accepted") for record in records.values()))

    def test_watcher_primes_application_announced_by_children_changed(self):
        script = [{"at_ms": 20, "kind": "children_changed", "index": 0}] + self.lazy_script
        suggestion, stored, errors = self.run_case(
            {"FAKE_ATSPI_LAZY": "1", "FAKE_ATSPI_LAZY_INITIAL": "0"},
            script=script)
        self.assertIsNotNone(
            suggestion, "children-changed did not prime the announced app; stderr: %s" % errors[-1000:])
        self.assertEqual((suggestion["heard"], suggestion["corrected"]), ("Wlet", "Welt"))
        records = stored.get("records", {})
        self.assertTrue(records and all(record.get("is_accepted") for record in records.values()))

    def test_watcher_retries_a_source_text_read_that_is_not_ready(self):
        # Later edits give the 50 ms retry room even when the test process is
        # scheduled late; the real bus can delay the first read the same way.
        retry_script = [dict(item) for item in self.script]
        retry_script[2] = dict(retry_script[2], at_ms=500)
        retry_script[3] = dict(retry_script[3], at_ms=520)
        suggestion, stored, errors = self.run_case(
            {"FAKE_ATSPI_FIRST_READ_FAILS": "1"}, script=retry_script)
        self.assertIsNotNone(suggestion, "the retried read produced no suggestion; stderr: %s" % errors[-1000:])
        self.assertEqual(suggestion["heard"], "Wlet")
        self.assertEqual(suggestion["corrected"], "Welt")
        self.assertIn("event read pending", errors)
        records = stored.get("records", {})
        self.assertTrue(records and all(record.get("is_accepted") for record in records.values()))


if __name__ == "__main__":
    unittest.main()
