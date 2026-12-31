#!/usr/bin/env python3
"""fvcorrect - offer a corrected word for the FluidVoice dictionary.

On the Mac FluidVoice watches the focused text field after dictation and asks
whether a word it misheard should be added to the custom dictionary. On a Linux
desktop where Voxtype delivers the dictation instead, nothing watches that
field. This helper fills the gap for the plugin: it listens to AT-SPI text
changes, learns which text object received a Voxtype dictation from the
outcome file (and the AT-SPI insertion event), and compares the field's text
while the user edits it. A word or phrase correction inside the inserted range
is recorded and offered as one JSON line on stdout:

    {"type":"suggestion","id":"...","heard":"Wlet","corrected":"Welt"}

Decisions come back as JSON lines on stdin:

    {"type":"decision","id":"...","outcome":"accepted"}
    {"type":"decision","id":"...","outcome":"ignored"}
    {"type":"decision","id":"...","outcome":"dismissed"}

State (the pair policy: accepted pairs, dismissed cooldowns, occurrences) is
kept in a small JSON file under XDG_STATE_HOME. Field text is only held in
memory during the observation window and is never written to disk or logged.

Requires PyGObject with the Atspi typelib; without it the helper exits quietly
so the plugin still works on a machine that has no accessibility bus.

Standard library only apart from the optional AT-SPI runtime used in main().
"""

import argparse
import json
import os
import sys
import time
import unicodedata
import uuid

# FluidVoice stores custom words and aliases up to 128 characters, so phrase
# corrections use the same bound.
MAX_CANDIDATE_LENGTH = 128
MAX_COMBINED_LENGTH = 256
MAX_FIELD_LENGTH = 100_000
MATCH_LOOKBACK_MS = 3000
MATCH_WINDOW_MS = 3000
RECENT_EVENT_MS = 8000

# GTK4 builds accessible objects lazily: a text widget gets its AT-SPI context
# only after a client asks its parent for children through GetChildAtIndex.
# Chromium and Electron keep their renderer accessibility tree off on Linux
# until a client calls GetAttributes on a frame; once woken they build the
# tree and emit text-changed signals themselves. The watcher therefore walks
# newly announced and already-running accessible trees once and asks each
# application and top-level frame for its attributes on the way (never text or
# accessible names).
PRIME_MAX_DEPTH = 16
PRIME_MAX_CHILDREN = 80
PRIME_MAX_NODES = 600
PRIME_STARTUP_NODES = 4000
PRIME_STARTUP_APPS = 32

EDGE_PUNCTUATION = set(".,!?;:\"“”‘’()[]{}")
BOUNDARY_PUNCTUATION = set(",!?;:\"“”()[]{}<>")
CONNECTORS = set("'-’")


# ---------------------------------------------------------------------------
# text comparison and candidate detection, ported from FluidVoice 1.6.15
# AutomaticDictionaryCorrectionDetector and DictionaryCorrectionEditPolicy
# ---------------------------------------------------------------------------

def _whitespace(ch):
    return ch.isspace()


def _is_alnum(ch):
    # FluidVoice uses CharacterSet.alphanumerics, which includes letters,
    # combining marks and numbers in every script.
    return unicodedata.category(ch)[0] in "LMN"


def _is_letter(ch):
    return unicodedata.category(ch)[0] == "L"


def _is_boundary(ch):
    return _whitespace(ch) or ch in BOUNDARY_PUNCTUATION


def _is_edge(ch):
    return _whitespace(ch) or ch in EDGE_PUNCTUATION


class Change:
    __slots__ = ("old_start", "old_len", "new_start", "new_len")

    def __init__(self, old_start, old_len, new_start, new_len):
        self.old_start = old_start
        self.old_len = old_len
        self.new_start = new_start
        self.new_len = new_len


def text_change(before, after):
    if before == after:
        return None
    shared = min(len(before), len(after))
    prefix = 0
    while prefix < shared and before[prefix] == after[prefix]:
        prefix += 1
    suffix = 0
    old_remaining = len(before) - prefix
    new_remaining = len(after) - prefix
    while suffix < min(old_remaining, new_remaining) and before[len(before) - suffix - 1] == after[len(after) - suffix - 1]:
        suffix += 1
    return Change(prefix, len(before) - prefix - suffix, prefix, len(after) - prefix - suffix)


def is_change_inside_inserted_range(change, inserted_range, allows_insertion_at_end=False):
    start, length = inserted_range
    if start < 0 or length <= 0:
        return False
    end = start + length
    if change.old_len == 0:
        return change.old_start >= start and (
            change.old_start < end or (allows_insertion_at_end and change.old_start == end)
        )
    return change.old_start >= start and change.old_start + change.old_len <= end


def expanded_token_range(text, start, length):
    safe_start = max(0, min(start, len(text)))
    safe_end = max(safe_start, min(start + length, len(text)))
    left = safe_start
    right = safe_end
    while left > 0 and not _is_boundary(text[left - 1]):
        left -= 1
    while right < len(text) and not _is_boundary(text[right]):
        right += 1
    return left, right - left


def cleaned_candidate(value):
    left = 0
    right = len(value)
    while left < right and _is_edge(value[left]):
        left += 1
    while right > left and _is_edge(value[right - 1]):
        right -= 1
    return " ".join(value[left:right].split())


def is_valid_candidate(value):
    if not value or len(value) > MAX_CANDIDATE_LENGTH:
        return False
    return any(_is_alnum(ch) for ch in value)


def is_meaningful_correction(heard, corrected):
    heard_chars = [ch for ch in heard if _is_alnum(ch)]
    corrected_chars = [ch for ch in corrected if _is_alnum(ch)]
    if len(heard_chars) < 2 or len(corrected_chars) < 2:
        return False
    if not any(_is_letter(ch) for ch in heard_chars):
        return False
    if not any(_is_letter(ch) for ch in corrected_chars):
        return False
    return "".join(heard_chars) != "".join(corrected_chars)


def _is_single_word(text):
    if not text or len(text) > MAX_CANDIDATE_LENGTH:
        return False
    for ch in text:
        if _is_alnum(ch) or unicodedata.category(ch)[0] == "M" or ch in CONNECTORS:
            continue
        return False
    return True


def _is_inflection(base, changed):
    if len(base) < 3 or not all("a" <= ch <= "z" for ch in base):
        return False
    if changed == base + "'s" or changed == base + "’s":
        return True
    if not base.endswith("s") and changed == base + "s":
        return True
    if base.endswith(("s", "x", "z", "ch", "sh")) and changed == base + "es":
        return True
    if base.endswith("y") and base[-2] not in "aeiou" and changed == base[:-1] + "ies":
        return True
    if len(base) < 4:
        return False
    if changed == base + "ed" or changed == base + "ing":
        return True
    if base.endswith("e"):
        return changed == base + "d" or changed == base[:-1] + "ing"
    return False


def edit_policy_allows(heard, corrected):
    if not heard or not corrected:
        return False
    before = heard.lower()
    after = corrected.lower()
    if before == after:
        return heard != corrected
    # The inflection exclusion describes a single word (cat -> cats); a phrase
    # rewrite is judged by is_meaningful_correction alone.
    if _is_single_word(heard) and _is_single_word(corrected):
        return not _is_inflection(before, after) and not _is_inflection(after, before)
    return True


def candidate(before, after, inserted_range, allows_insertion_at_end=False):
    change = text_change(before, after)
    if change is None:
        return None
    if not is_change_inside_inserted_range(change, inserted_range, allows_insertion_at_end):
        return None
    old_token_start, old_token_len = expanded_token_range(before, change.old_start, change.old_len)
    new_token_start, new_token_len = expanded_token_range(after, change.new_start, change.new_len)
    inserted_start, inserted_len = inserted_range
    if old_token_start < inserted_start or old_token_start + old_token_len > inserted_start + inserted_len:
        return None
    heard = cleaned_candidate(before[old_token_start:old_token_start + old_token_len])
    corrected = cleaned_candidate(after[new_token_start:new_token_start + new_token_len])
    if not is_valid_candidate(heard) or not is_valid_candidate(corrected):
        return None
    if not is_meaningful_correction(heard, corrected):
        return None
    if not edit_policy_allows(heard, corrected):
        return None
    if heard == corrected:
        return None
    if len(heard) + len(corrected) > MAX_COMBINED_LENGTH:
        return None
    return {"heard": heard, "corrected": corrected}


def is_word_continuation_at_inserted_range_end(change, after, inserted_range):
    start, length = inserted_range
    if length <= 0:
        return False
    end = start + length
    if change.old_len != 0 or change.old_start != end:
        return False
    if change.new_start + change.new_len > len(after):
        return False
    inserted_text = after[change.new_start:change.new_start + change.new_len]
    return bool(inserted_text) and all(not _is_boundary(ch) for ch in inserted_text)


def corrected_token_range(before, after):
    change = text_change(before, after)
    if change is None:
        return None
    return expanded_token_range(after, change.new_start, change.new_len)


def change_continues_candidate(change, after, candidate_range):
    start, length = candidate_range
    end = start + length
    if change.old_len > 0:
        return max(change.old_start, start) < min(change.old_start + change.old_len, end)
    if change.old_start < start or change.old_start > end:
        return False
    if change.old_start != end:
        return True
    if change.new_start + change.new_len > len(after):
        return False
    inserted_text = after[change.new_start:change.new_start + change.new_len]
    return all(not _is_boundary(ch) for ch in inserted_text)


# ---------------------------------------------------------------------------
# suggestion policy, ported from AutomaticDictionarySuggestionPolicy
# ---------------------------------------------------------------------------

class PolicyConfig:
    def __init__(self, required_occurrences=1, occurrence_window_sec=7 * 24 * 3600,
                 dismissed_cooldown_sec=7 * 24 * 3600, max_session_ignores=3,
                 retention_sec=30 * 24 * 3600, max_stored_pairs=200):
        self.required_occurrences = required_occurrences
        self.occurrence_window_sec = occurrence_window_sec
        self.dismissed_cooldown_sec = dismissed_cooldown_sec
        self.max_session_ignores = max_session_ignores
        self.retention_sec = retention_sec
        self.max_stored_pairs = max_stored_pairs


def normalize_phrase(value):
    text = unicodedata.normalize("NFKD", str(value or "").strip())
    folded = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return " ".join(folded.casefold().split())


class SuggestionPolicy:
    def __init__(self, path, config=None):
        self.path = path
        self.config = config or PolicyConfig()
        self.session_ignore_count = 0
        self.records = {}
        self._load()

    def _pair_key(self, heard, corrected):
        return normalize_phrase(heard) + "\x1f" + normalize_phrase(corrected)

    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return
        records = payload.get("records") if isinstance(payload, dict) else None
        if not isinstance(records, dict):
            return
        for key, record in records.items():
            if not isinstance(record, dict):
                continue
            cleaned = {
                "heard": str(record.get("heard") or ""),
                "corrected": str(record.get("corrected") or ""),
                "occurrences": [float(t) for t in record.get("occurrences", []) if isinstance(t, (int, float))],
                "last_shown_at": float(record["last_shown_at"]) if isinstance(record.get("last_shown_at"), (int, float)) else None,
                "dismissed_until": float(record["dismissed_until"]) if isinstance(record.get("dismissed_until"), (int, float)) else None,
                "is_accepted": bool(record.get("is_accepted", False)),
            }
            self.records[str(key)] = cleaned

    def _save(self):
        directory = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        except OSError:
            return
        temporary = "%s.%d.tmp" % (self.path, os.getpid())
        payload = {"version": 1, "records": self.records}
        try:
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        except OSError:
            try:
                os.unlink(temporary)
            except OSError:
                pass

    def _prune(self, now):
        cfg = self.config
        kept = {}
        for key, record in self.records.items():
            activities = [t for t in record.get("occurrences", []) if isinstance(t, (int, float))]
            if record.get("last_shown_at") is not None:
                activities.append(record["last_shown_at"])
            latest = max(activities) if activities else None
            if record.get("is_accepted") or (latest is not None and now - latest <= cfg.retention_sec):
                kept[key] = record
        if len(kept) > cfg.max_stored_pairs:
            ordered = sorted(
                kept.items(),
                key=lambda item: item[1].get("last_shown_at") if item[1].get("last_shown_at") is not None else float("-inf"),
                reverse=True,
            )
            kept = dict(ordered[:cfg.max_stored_pairs])
        self.records = kept

    def should_show(self, candidate, now):
        cfg = self.config
        self._prune(now)
        key = self._pair_key(candidate["heard"], candidate["corrected"])
        record = self.records.get(key)
        if record is None:
            record = {"heard": candidate["heard"], "corrected": candidate["corrected"],
                      "occurrences": [], "last_shown_at": None, "dismissed_until": None,
                      "is_accepted": False}
            self.records[key] = record
        record["occurrences"] = [t for t in record["occurrences"] if now - t <= cfg.occurrence_window_sec]
        record["occurrences"].append(now)
        self._save()

        corrected = normalize_phrase(candidate["corrected"])
        occurrence_count = 0
        for other in self.records.values():
            if normalize_phrase(other.get("corrected", "")) != corrected:
                continue
            occurrence_count += sum(1 for t in other.get("occurrences", []) if now - t <= cfg.occurrence_window_sec)
        dismissed_until = record.get("dismissed_until")
        return (
            not record.get("is_accepted")
            and (dismissed_until is None or dismissed_until <= now)
            and occurrence_count >= cfg.required_occurrences
            and self.session_ignore_count < cfg.max_session_ignores
        )

    def mark_shown(self, candidate, now):
        key = self._pair_key(candidate["heard"], candidate["corrected"])
        record = self.records.get(key)
        if record is None:
            return
        record["last_shown_at"] = now
        self._save()

    def record(self, outcome, candidate, now):
        key = self._pair_key(candidate["heard"], candidate["corrected"])
        record = self.records.get(key)
        if record is None:
            return
        if outcome in ("accepted", "ignored"):
            record["is_accepted"] = True
            record["dismissed_until"] = None
        elif outcome in ("dismissed", "timed_out"):
            record["dismissed_until"] = now + self.config.dismissed_cooldown_sec
            self.session_ignore_count += 1
        else:
            return
        self._save()


# ---------------------------------------------------------------------------
# watcher: matches AT-SPI insertions with Voxtype outcomes and tracks edits
# ---------------------------------------------------------------------------

class PendingCorrection:
    def __init__(self, before_value, after_value, inserted_range, corrected_range):
        self.before_value = before_value
        self.after_value = after_value
        self.inserted_range = inserted_range
        self.corrected_range = corrected_range
        self.finalized = False


class ObservationSession:
    def __init__(self, key, source, last_value, inserted_range, started_ms, deadline_ms):
        self.key = key
        self.source = source
        self.last_value = last_value
        self.inserted_range = inserted_range
        self.started_ms = started_ms
        self.deadline_ms = deadline_ms
        self.pending = None
        self.pending_due_ms = None


class CorrectionWatcher:
    def __init__(self, policy, inactivity_ms=3000, completion_ms=1000, observe_seconds=30,
                 max_field_length=MAX_FIELD_LENGTH, debug=None):
        self.policy = policy
        self.inactivity_ms = inactivity_ms
        self.completion_ms = completion_ms
        self.observe_ms = int(observe_seconds * 1000)
        self.max_field_length = max_field_length
        self.debug = debug or (lambda message: None)
        self.recent_inserts = []
        self.pending_outcome = None
        self.session = None
        self.active_suggestions = {}

    def _prune_events(self, now_ms):
        cutoff = now_ms - RECENT_EVENT_MS
        self.recent_inserts = [event for event in self.recent_inserts if event["t_ms"] >= cutoff]

    def handle_insert(self, now_ms, key, offset, length, data, full_text, source=None):
        if not isinstance(data, str) or not data:
            return
        event = {
            "t_ms": now_ms,
            "key": key,
            "offset": offset,
            "length": len(data),
            "data": data,
            "full_text": full_text,
            "source": source,
        }
        self.recent_inserts.append(event)
        self._prune_events(now_ms)
        if self.session is not None and self.session.key == key:
            self._edit(now_ms, key, full_text, source)
            return
        self._try_match_outcome(now_ms)

    def handle_delete(self, now_ms, key, full_text, source=None):
        if self.session is not None and self.session.key == key:
            self._edit(now_ms, key, full_text, source)

    def handle_outcome(self, now_ms, payload):
        if not isinstance(payload, dict):
            return
        if payload.get("outcome") != "ok":
            return
        try:
            chars = int(payload.get("chars"))
            at_ms = int(payload.get("at_ms", now_ms))
        except (TypeError, ValueError):
            return
        if chars <= 0 or chars > self.max_field_length:
            return
        # A new dictation replaces any observation still running from earlier.
        self.session = None
        self.pending_outcome = {
            "at_ms": at_ms,
            "chars": chars,
            "deadline_ms": now_ms + MATCH_WINDOW_MS,
        }
        self._try_match_outcome(now_ms)

    def _try_match_outcome(self, now_ms):
        pending = self.pending_outcome
        if pending is None:
            return
        if now_ms > pending["deadline_ms"]:
            self.pending_outcome = None
            return
        earliest = pending["at_ms"] - MATCH_LOOKBACK_MS
        groups = {}
        for event in self.recent_inserts:
            if event["t_ms"] < earliest:
                continue
            groups.setdefault(event["key"], []).append(event)

        matches = []
        for key, events in groups.items():
            events = sorted(events, key=lambda item: (item["t_ms"], item["offset"]))
            # Earlier typing or a previous dictation can sit next to the new
            # insertion in the same field, so every contiguous offset chain is
            # considered, not only one running from the oldest event.
            for first_index in range(len(events)):
                expected = events[first_index]["offset"]
                start = events[first_index]["offset"]
                total = 0
                for index in range(first_index, len(events)):
                    event = events[index]
                    if event["offset"] != expected:
                        break
                    if index > first_index and event["t_ms"] - events[index - 1]["t_ms"] > 1000:
                        break
                    expected += event["length"]
                    total += event["length"]
                    if total > pending["chars"]:
                        break
                    if total != pending["chars"]:
                        continue
                    final_text = event["full_text"]
                    if not isinstance(final_text, str) or len(final_text) > self.max_field_length:
                        break
                    if start < 0 or start + total > len(final_text):
                        break
                    if event["offset"] + event["length"] > len(final_text):
                        break
                    score = abs(event["t_ms"] - pending["at_ms"])
                    matches.append((score, key, start, total, final_text, event["source"]))
                    break

        if not matches:
            return
        matches.sort(key=lambda item: item[0])
        _score, key, start, total, final_text, source = matches[0]
        self.pending_outcome = None
        self.session = ObservationSession(
            key=key,
            source=source,
            last_value=final_text,
            inserted_range=[start, total],
            started_ms=now_ms,
            deadline_ms=now_ms + self.observe_ms,
        )
        self.debug("observing %s at %d for %d chars" % (key, start, total))

    def _edit(self, now_ms, key, full_text, source):
        session = self.session
        if session is None or session.key != key:
            return
        if now_ms > session.deadline_ms:
            self.session = None
            return
        if not isinstance(full_text, str) or len(full_text) > self.max_field_length:
            self.session = None
            return
        if full_text == session.last_value:
            return
        change = text_change(session.last_value, full_text)
        if change is None:
            return
        allows_end = is_word_continuation_at_inserted_range_end(change, full_text, session.inserted_range)
        inside = is_change_inside_inserted_range(change, session.inserted_range, allows_end)

        if session.pending is not None:
            pending = session.pending
            if pending.finalized:
                return
            if full_text == "":
                # Submitting a message clears the composer before the completion
                # pause ends. That is a destructive edit for the text field but
                # the corrected text was already there; keep the captured
                # before/after values and offer the suggestion now.
                pending.finalized = True
                original = session.pending_due_ms if session.pending_due_ms is not None else now_ms + self.completion_ms
                session.pending_due_ms = min(original, now_ms + self.completion_ms)
                session.last_value = full_text
                session.inserted_range[1] = 0
                return
            if pending.corrected_range is not None:
                continues = change_continues_candidate(change, full_text, pending.corrected_range)
            else:
                continues = inside
            if continues:
                pending.after_value = full_text
                pending.corrected_range = corrected_token_range(pending.before_value, full_text)
                session.inserted_range[1] = max(0, session.inserted_range[1] + change.new_len - change.old_len)
                session.pending_due_ms = now_ms + self.inactivity_ms
            else:
                original = session.pending_due_ms if session.pending_due_ms is not None else now_ms + self.completion_ms
                session.pending_due_ms = min(original, now_ms + self.completion_ms)
        elif inside:
            session.pending = PendingCorrection(
                before_value=session.last_value,
                after_value=full_text,
                inserted_range=[session.inserted_range[0], session.inserted_range[1]],
                corrected_range=corrected_token_range(session.last_value, full_text),
            )
            session.inserted_range[1] = max(0, session.inserted_range[1] + change.new_len - change.old_len)
            session.pending_due_ms = now_ms + self.inactivity_ms
        elif change.old_start + change.old_len <= session.inserted_range[0]:
            session.inserted_range[0] = max(0, session.inserted_range[0] + change.new_len - change.old_len)
        elif change.old_start < session.inserted_range[0] + session.inserted_range[1]:
            # An edit overlapping the dictation boundary is not a safe correction.
            self.session = None
            return

        session.last_value = full_text
        if source is not None:
            session.source = source

    def tick(self, now_ms):
        if self.pending_outcome is not None and now_ms > self.pending_outcome["deadline_ms"]:
            self.pending_outcome = None
        session = self.session
        if session is None:
            return None
        if now_ms > session.deadline_ms:
            self.session = None
            return None
        if session.pending is None or session.pending_due_ms is None or now_ms < session.pending_due_ms:
            return None
        pending = session.pending
        self.session = None
        found = candidate(pending.before_value, pending.after_value, pending.inserted_range, allows_insertion_at_end=True)
        if found is None:
            return None
        now_s = now_ms / 1000.0
        if not self.policy.should_show(found, now=now_s):
            return None
        self.policy.mark_shown(found, now=now_s)
        suggestion = {
            "type": "suggestion",
            "id": uuid.uuid4().hex,
            "heard": found["heard"],
            "corrected": found["corrected"],
        }
        self.active_suggestions[suggestion["id"]] = found
        return suggestion

    def apply_decision(self, suggestion_id, outcome, now_ms):
        candidate_pair = self.active_suggestions.pop(str(suggestion_id), None)
        if candidate_pair is None:
            return False
        if outcome not in ("accepted", "ignored", "dismissed", "timed_out"):
            return False
        self.policy.record(outcome, candidate_pair, now=now_ms / 1000.0)
        return True


# ---------------------------------------------------------------------------
# AT-SPI runtime; each piece is isolated so the logic above stays testable
# without a desktop bus
# ---------------------------------------------------------------------------

def source_key(source):
    try:
        pid = source.get_process_id()
    except Exception:
        pid = 0
    path = ""
    try:
        path = str(getattr(source, "path", "") or "")
    except Exception:
        path = ""
    if not path:
        try:
            path = str(source.get_id())
        except Exception:
            path = str(id(source))
    return "%s:%s" % (pid, path)


def wake_accessible(node):
    """Request attributes on an accessible to wake Chromium/Electron trees.

    Chromium keeps renderer accessibility off on Linux until a client calls
    GetAttributes on a frame. The returned attributes are discarded.
    """
    getter = getattr(node, "get_attributes", None)
    if not callable(getter):
        return
    try:
        getter()
    except Exception:
        pass


def prime_accessible(node, budget=None):
    """Query an accessible subtree so lazily-created child contexts exist.

    Returns the number of accessibles touched. Only child counts, child
    references and frame attributes are read; field text and accessible names
    stay untouched.
    """
    if budget is None:
        budget = {"nodes": PRIME_MAX_NODES}
    spent = 0
    stack = [(node, 0)]
    while stack and budget["nodes"] > 0:
        current, depth = stack.pop()
        if current is None or depth > PRIME_MAX_DEPTH:
            continue
        budget["nodes"] -= 1
        spent += 1
        if depth <= 1:
            wake_accessible(current)
        try:
            count = current.get_child_count()
        except Exception:
            continue
        if not isinstance(count, int) or count <= 0:
            continue
        children = []
        for index in range(min(count, PRIME_MAX_CHILDREN)):
            try:
                child = current.get_child_at_index(index)
            except Exception:
                continue
            if child is not None:
                children.append((child, depth + 1))
        stack.extend(reversed(children))
    return spent


def prime_desktop(Atspi, debug=None):
    """Prime trees of applications already open when the watcher starts."""
    try:
        desktop = Atspi.get_desktop(0)
        app_count = desktop.get_child_count()
    except Exception:
        return 0
    if not isinstance(app_count, int):
        return 0
    remaining = PRIME_STARTUP_NODES
    spent_total = 0
    for index in range(min(app_count, PRIME_STARTUP_APPS)):
        if remaining <= 0:
            break
        try:
            app = desktop.get_child_at_index(index)
        except Exception:
            continue
        if app is None:
            continue
        per_app = {"nodes": min(PRIME_MAX_NODES, remaining)}
        spent = prime_accessible(app, per_app)
        remaining -= spent
        spent_total += spent
    if debug is not None and spent_total:
        debug("primed %d accessibles" % spent_total)
    return spent_total


def announced_child(event):
    """Return the accessible named by a children-changed:add event, if any."""
    data = getattr(event, "any_data", None)
    if data is not None and callable(getattr(data, "get_child_count", None)):
        return data
    source = getattr(event, "source", None) or getattr(event, "sender", None)
    if source is None:
        return None
    try:
        index = int(getattr(event, "detail1", -1) or -1)
    except (TypeError, ValueError):
        return None
    if index < 0:
        return None
    try:
        return source.get_child_at_index(index)
    except Exception:
        return None


def default_runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()


def default_outcome_path():
    return os.path.join(default_runtime_dir(), "voxtype", "outcome.json")


def default_state_path():
    state_home = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state_home, "fluidvoice-corrections.json")


def emit(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def parse_decision_line(line):
    line = str(line or "").strip()
    if not line:
        return None
    try:
        payload = json.loads(line)
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("type") != "decision":
        return None
    suggestion_id = payload.get("id")
    outcome = payload.get("outcome")
    if not isinstance(suggestion_id, str) or not suggestion_id:
        return None
    if outcome not in ("accepted", "ignored", "dismissed", "timed_out"):
        return None
    return suggestion_id, outcome


class OutcomePoller:
    def __init__(self, path):
        self.path = path
        self.signature = None
        self.primed = False

    def prime(self, now_ms):
        # Called once at startup. An outcome already in the file describes an
        # earlier dictation and must not be replayed; when the file does not
        # exist yet (first dictation after login) its first appearance is news.
        self.read(now_ms)
        self.primed = True

    def read(self, now_ms):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        signature = (payload.get("session_started_at_ms"), payload.get("at_ms"))
        changed = signature != self.signature
        self.signature = signature
        if not self.primed:
            self.primed = True
            return None
        if not changed:
            return None
        if payload.get("outcome") == "ok":
            return {"payload": payload, "now_ms": now_ms}
        return None


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Offer corrected words for the FluidVoice dictionary")
    parser.add_argument("--outcome", default=default_outcome_path(), help="Voxtype outcome.json path")
    parser.add_argument("--state", default=default_state_path(), help="suggestion policy state file")
    parser.add_argument("--ask-after", type=int, default=1, help="corrections before a suggestion (default 1)")
    parser.add_argument("--inactivity-ms", type=int, default=3000, help="wait after the last edit before evaluating")
    parser.add_argument("--completion-ms", type=int, default=1000, help="wait after the user leaves the corrected word")
    parser.add_argument("--observe-seconds", type=float, default=30.0, help="how long to watch after a dictation")
    parser.add_argument("--debug", action="store_true", help="write lifecycle events to stderr (never field text)")
    return parser.parse_args(argv)


def debug_logger(enabled):
    if not enabled:
        return lambda message: None

    def log(message):
        sys.stderr.write("fvcorrect: %s\n" % message)
        sys.stderr.flush()

    return log


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    debug = debug_logger(args.debug)
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi, GLib
    except Exception as error:
        debug("AT-SPI unavailable: %s" % error)
        return 0

    policy = SuggestionPolicy(args.state, PolicyConfig(required_occurrences=max(1, args.ask_after)))
    watcher = CorrectionWatcher(
        policy,
        inactivity_ms=max(1, args.inactivity_ms),
        completion_ms=max(1, args.completion_ms),
        observe_seconds=max(1.0, args.observe_seconds),
        debug=debug,
    )
    poller = OutcomePoller(args.outcome)
    stdin_buffer = {"text": ""}

    try:
        Atspi.init()
    except Exception as error:
        debug("AT-SPI init failed: %s" % error)
        return 0

    def emit_suggestion(suggestion):
        if suggestion is not None:
            # The candidate words stay out of debug output too: the watcher
            # promises never to log text from a watched field.
            debug("suggestion %s ready" % suggestion["id"])
            emit(suggestion)

    def poll():
        try:
            now_ms = int(time.time() * 1000)
            emit_suggestion(watcher.tick(now_ms))
            found = poller.read(now_ms)
            if found is not None:
                watcher.handle_outcome(found["now_ms"], found["payload"])
                emit_suggestion(watcher.tick(now_ms))
        except Exception as error:
            debug("poll error: %s" % type(error).__name__)
        return True

    def handle_stdin(fd, condition):
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            return False
        if not chunk:
            debug("stdin closed")
            Atspi.event_quit()
            return False
        stdin_buffer["text"] += chunk.decode("utf-8", "replace")
        while "\n" in stdin_buffer["text"]:
            line, stdin_buffer["text"] = stdin_buffer["text"].split("\n", 1)
            parsed = parse_decision_line(line)
            if parsed is None:
                continue
            now_ms = int(time.time() * 1000)
            watcher.apply_decision(parsed[0], parsed[1], now_ms)
        return True

    def stop(*_args):
        Atspi.event_quit()
        return False

    def process_event(event_type, detail1, detail2, any_data, source, text, now_ms):
        try:
            if not isinstance(text, str) or len(text) > MAX_FIELD_LENGTH:
                return
            key = source_key(source)
            if event_type == "object:text-changed:insert":
                data = any_data
                if not isinstance(data, str) or not data:
                    data = text[detail1:detail1 + detail2]
                watcher.handle_insert(now_ms, key, detail1, len(data), data, text, source)
            else:
                watcher.handle_delete(now_ms, key, text, source)
            emit_suggestion(watcher.tick(now_ms))
        except Exception as error:
            debug("event error: %s: %s" % (type(error).__name__, error))

    def read_source_text(source):
        text = Atspi.Text.get_text(source, 0, -1)
        if not isinstance(text, str):
            raise TypeError("source text read returned no string")
        return text

    retry_delays_ms = (50, 100, 200, 400, 800)

    def read_later(attempt, event_type, detail1, detail2, any_data, source, now_ms):
        if attempt >= len(retry_delays_ms):
            debug("event error: source text stayed unreadable")
            return False

        def retry():
            try:
                text = read_source_text(source)
            except Exception as error:
                debug("event read retry: %s" % type(error).__name__)
                read_later(attempt + 1, event_type, detail1, detail2, any_data, source, now_ms)
                return False
            process_event(event_type, detail1, detail2, any_data, source, text, now_ms)
            return False

        GLib.timeout_add(retry_delays_ms[attempt], retry)
        return False

    def on_event(event):
        try:
            event_type = str(getattr(event, "type", ""))
            if event_type == "object:children-changed:add":
                target = announced_child(event)
                if target is not None:
                    prime_accessible(target)
                return
            if event_type not in (
                "object:text-changed:insert",
                "object:text-changed:delete",
                "object:text-changed:update",
            ):
                return
            # Libatspi fills source with the changed accessible; sender is the
            # application root. Some bindings leave source unset, so fall back.
            source = getattr(event, "source", None)
            if source is None:
                source = getattr(event, "sender", None)
            if source is None:
                return
            detail1 = int(getattr(event, "detail1", 0) or 0)
            detail2 = int(getattr(event, "detail2", 0) or 0)
            any_data = getattr(event, "any_data", "")
            now_ms = int(time.time() * 1000)
            try:
                text = read_source_text(source)
            except Exception as error:
                # GTK can announce the first change before the accessible object
                # is registered on the bus. Keep the event fields and read the
                # same source once the object resolves.
                debug("event read pending: %s" % type(error).__name__)
                read_later(0, event_type, detail1, detail2, any_data, source, now_ms)
                return
            process_event(event_type, detail1, detail2, any_data, source, text, now_ms)
        except Exception as error:
            debug("event error: %s: %s" % (type(error).__name__, error))

    listener = Atspi.EventListener.new(on_event)
    for event_type in (
        "object:children-changed:add",
        "object:text-changed:insert",
        "object:text-changed:delete",
        "object:text-changed:update",
    ):
        try:
            listener.register(event_type)
        except Exception:
            pass

    def prime_once():
        prime_desktop(Atspi, debug)
        return False

    poller.prime(int(time.time() * 1000))
    GLib.timeout_add(50, prime_once)
    GLib.timeout_add(100, poll)
    try:
        GLib.io_add_watch(0, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, handle_stdin)
    except Exception:
        pass
    signal_add = None
    try:
        from gi.repository import GLibUnix
        signal_add = GLibUnix.signal_add
    except Exception:
        signal_add = getattr(GLib, "unix_signal_add", None)
    if signal_add is not None:
        for signal_name in ("SIGTERM", "SIGINT"):
            try:
                import signal as signal_module
                signal_add(GLib.PRIORITY_DEFAULT, getattr(signal_module, signal_name), stop)
            except Exception:
                pass
    debug("watching outcome %s" % args.outcome)
    try:
        Atspi.event_main()
    except Exception as error:
        debug("event loop ended: %s" % error)
    return 0


if __name__ == "__main__":
    sys.exit(main())
