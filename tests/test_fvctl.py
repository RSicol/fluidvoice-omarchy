#!/usr/bin/env python3
"""Tests for bin/fvctl.py against tools/fake-fluidvoice.py.

Every test drives the real helper as a subprocess, so the contract that matters
in the panel - one JSON line on stdout plus a meaningful exit code - is what is
being tested. No test ever talks to a real FluidVoice, and no real dictionary
content is used anywhere.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import unittest

import write_scenarios

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FVCTL = os.path.join(ROOT, "bin", "fvctl.py")
TOOLS = os.path.join(ROOT, "tools")
sys.path.insert(0, TOOLS)

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("fake_fluidvoice", os.path.join(TOOLS, "fake-fluidvoice.py"))
fake = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake)


class HelperCase(unittest.TestCase):
    """Starts one fake per test class and keeps the helper's argument shape."""

    server_options = {}

    @classmethod
    def setUpClass(cls):
        cls.server, cls.thread, cls.state = fake.serve(**cls.server_options)
        cls.endpoint = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def run_helper(self, *args, endpoint=None, timeout=20):
        command = [sys.executable, FVCTL, "--endpoint", endpoint or self.endpoint] + list(args)
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        stdout = completed.stdout
        self.assertEqual(stdout.count("\n"), 1, "helper must print exactly one line, got: %r" % stdout)
        self.assertTrue(stdout.endswith("\n"))
        return completed.returncode, json.loads(stdout)

    def words(self):
        code, payload = self.run_helper("words", "list")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        return payload


class ReadOnlyContract(HelperCase):
    def test_status_reports_the_api_version(self):
        code, payload = self.run_helper("status")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["version"], "1.6.13")
        self.assertEqual(payload["endpoint"], self.endpoint)

    def test_words_list_shape_and_limit(self):
        payload = self.words()
        self.assertEqual(payload["count"], len(payload["items"]))
        self.assertEqual(payload["limit"], 256)
        texts = [item["text"] for item in payload["items"]]
        self.assertIn("Ansible", texts)

    def test_rules_list_keeps_the_id(self):
        code, payload = self.run_helper("rules", "list")
        self.assertEqual(code, 0)
        self.assertEqual(payload["count"], len(payload["items"]))
        self.assertTrue(all(item.get("id") for item in payload["items"]))

    def test_connection_refused_is_a_friendly_error(self):
        code, payload = self.run_helper("status", endpoint="http://127.0.0.1:1")
        self.assertEqual(code, 3)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["kind"], "connection")
        self.assertIn("refused", payload["error"])

    def test_only_loopback_endpoints_are_accepted(self):
        for endpoint in ("http://example.com:47733", "http://100.66.1.2:47733", "https://fluidvoice.local"):
            code, payload = self.run_helper("status", endpoint=endpoint)
            self.assertEqual(code, 2, endpoint)
            self.assertEqual(payload["kind"], "usage", endpoint)
            self.assertIn("loopback", payload["error"])
        for endpoint in ("http://localhost:%d" % self.server.server_address[1],
                         "http://127.0.0.1:%d" % self.server.server_address[1]):
            code, payload = self.run_helper("status", endpoint=endpoint)
            self.assertEqual(code, 0, endpoint)

    def test_wrong_host_header_is_reported_not_retried(self):
        code, payload = self.run_helper("--host-header", "127.0.0.1:47734", "status")
        self.assertEqual(code, 4)
        self.assertFalse(payload["ok"])
        self.assertIn("Host", payload["error"])


class HostHeaderFromApiPort(unittest.TestCase):
    """Without --host-header the Host header comes from --api-port."""

    @classmethod
    def setUpClass(cls):
        cls.server, cls.thread, _state = fake.serve(api_port=8787)
        cls.endpoint = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def run_helper(self, *args):
        completed = subprocess.run(
            [sys.executable, FVCTL, "--endpoint", self.endpoint] + list(args),
            capture_output=True, text=True, timeout=20)
        self.assertEqual(completed.stdout.count("\n"), 1, completed.stdout)
        return completed.returncode, json.loads(completed.stdout)

    def test_api_port_alone_builds_the_host_header(self):
        code, payload = self.run_helper("--api-port", "8787", "status")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["version"], "1.6.13")

    def test_the_default_port_does_not_answer_that_fake(self):
        code, payload = self.run_helper("status")
        self.assertEqual(code, 4)
        self.assertEqual(payload["kind"], "http")


class DenyList(HelperCase):
    """Private and out-of-scope routes must be unreachable from the helper."""

    def test_deny_list_covers_every_private_route(self):
        sys.path.insert(0, os.path.join(ROOT, "bin"))
        import importlib.util as loader
        spec = loader.spec_from_file_location("fvctl_module", FVCTL)
        module = loader.module_from_spec(spec)
        spec.loader.exec_module(module)

        for path in fake.ROUTES:
            if path in (module.HEALTH_PATH, module.WORDS_PATH, module.RULES_PATH):
                continue
            with self.assertRaises(module.FvError) as raised:
                module.Client(endpoint=self.endpoint).request("GET", path)
            self.assertEqual(raised.exception.kind, "deny")

        # Query strings and trailing segments must not slip past the check.
        for path in ("/v1/history?limit=5", "/v1/meetings/transcript/abc", "/v1/meetings/live",
                     "/v1/dictionary/custom-words/../history"):
            with self.assertRaises(module.FvError):
                module.assert_path_allowed(path)

    def test_denied_routes_are_never_requested(self):
        self.state.requests.clear()
        self.words()
        self.run_helper("rules", "list")
        self.run_helper("status")
        paths = {path for _, path in self.state.requests}
        self.assertEqual(paths, {"/v1/dictionary/custom-words", "/v1/dictionary/replacements", "/v1/health"})


class Writes(HelperCase):
    def setUp(self):
        self.server.mutate_on_post = False
        fresh = [{"text": "Ansible", "weight": 1.5, "aliases": ["ansibel"]},
                 {"text": "Kubergruen", "weight": 1.2, "aliases": []},
                 {"text": "Zahnradpumpe", "weight": 1.0, "aliases": []}]
        self.state.words = [dict(entry) for entry in fresh]
        self.state.rules = [dict(entry) for entry in fake.FAKE_RULES]

    def test_add_appends_and_reads_back(self):
        code, payload = self.run_helper("words", "add", "--text", "Ritzelwelle", "--weight", "1.4",
                                        "--alias", "Ritzel welle")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["readback"])
        self.assertTrue(payload["created"])
        self.assertEqual(payload["count"], 4)
        self.assertIsNone(payload.get("warning"))
        entry = next(item for item in payload["items"] if item["text"] == "Ritzelwelle")
        self.assertEqual(entry["weight"], 1.4)
        # The app normalizes aliases: trimmed, lower case, sorted, deduplicated.
        self.assertEqual(entry["aliases"], ["ritzel welle"])

    def test_add_existing_text_rewrites_instead_of_duplicating(self):
        code, payload = self.run_helper("words", "add", "--text", "ansible", "--weight", "2")
        self.assertEqual(code, 0)
        self.assertFalse(payload["created"])
        self.assertEqual(payload["count"], 3)
        matches = [item for item in payload["items"] if item["text"].lower() == "ansible"]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["text"], "ansible")

    def test_update_weight_keeps_count_and_other_entries(self):
        code, payload = self.run_helper("words", "update", "--text", "Kubergruen", "--weight", "1.9")
        self.assertEqual(code, 0)
        self.assertEqual(payload["count"], 3)
        entry = next(item for item in payload["items"] if item["text"] == "Kubergruen")
        self.assertEqual(entry["weight"], 1.9)
        self.assertEqual(len(payload["items"]), 3)

    def test_update_rename_removes_the_old_text(self):
        code, payload = self.run_helper("words", "update", "--text", "Zahnradpumpe",
                                        "--new-text", "Zahnradpumpe klein",
                                        "--alias", "Zahnrad pumpe")
        self.assertEqual(code, 0)
        texts = [item["text"] for item in payload["items"]]
        self.assertIn("Zahnradpumpe klein", texts)
        self.assertNotIn("Zahnradpumpe", texts)
        self.assertEqual(payload["count"], 3)
        self.assertEqual(payload["renamedFrom"], "Zahnradpumpe")

    def test_case_only_rename_is_a_change_and_not_a_failed_readback(self):
        code, payload = self.run_helper("words", "update", "--text", "Ansible", "--new-text", "ANSIBLE")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["readback"])
        self.assertEqual(payload["count"], 3)
        texts = [item["text"] for item in payload["items"]]
        self.assertIn("ANSIBLE", texts)
        self.assertNotIn("Ansible", texts)

    def test_update_of_missing_word_is_notfound(self):
        code, payload = self.run_helper("words", "update", "--text", "GibtEsNicht", "--weight", "1.1")
        self.assertEqual(code, 8)
        self.assertEqual(payload["kind"], "notfound")
        self.assertEqual(payload["count"], 3)

    def test_delete_needs_confirmation(self):
        code, payload = self.run_helper("words", "delete", "--text", "Ansible")
        self.assertEqual(code, 2)
        self.assertEqual(payload["kind"], "usage")
        self.assertEqual(len(self.state.word_list()), 3)

    def test_delete_with_confirmation_reads_back(self):
        code, payload = self.run_helper("words", "delete", "--text", "Ansible", "--confirm")
        self.assertEqual(code, 0)
        self.assertEqual(payload["count"], 2)
        self.assertEqual(payload["deleted"], "Ansible")
        self.assertNotIn("Ansible", [item["text"] for item in self.state.word_list()])

    def test_delete_of_last_word_empties_the_list(self):
        for word in ("Ansible", "Kubergruen", "Zahnradpumpe"):
            code, payload = self.run_helper("words", "delete", "--text", word, "--confirm")
            self.assertEqual(code, 0)
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["items"], [])

    def test_concurrent_app_write_shows_up_as_a_conflict(self):
        self.server.mutate_on_post = True
        code, payload = self.run_helper("words", "add", "--text", "Ritzelwelle")
        self.server.mutate_on_post = False
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["conflict"])
        self.assertIn("expected", payload["warning"])
        self.assertEqual(payload["count"], 5)

    def test_word_limit_is_enforced_before_writing(self):
        self.state.words = [{"text": "Wort%03d" % index, "weight": 1.0, "aliases": []} for index in range(256)]
        code, payload = self.run_helper("words", "add", "--text", "EinesZuViel")
        self.assertEqual(code, 7)
        self.assertEqual(payload["kind"], "limit")
        self.assertEqual(len(self.state.word_list()), 256)

    def test_existing_word_can_still_be_updated_at_the_limit(self):
        self.state.words = [{"text": "Wort%03d" % index, "weight": 1.0, "aliases": []} for index in range(256)]
        code, payload = self.run_helper("words", "update", "--text", "Wort000", "--weight", "1.7")
        self.assertEqual(code, 0)
        self.assertEqual(payload["count"], 256)

    def test_add_existing_word_keeps_the_stored_fields(self):
        self.state.words = [
            {"text": "Ansible", "weight": 1.5, "aliases": ["alt"], "id": "id-1", "profile": "p-1"},
            {"text": "Kubergruen", "weight": 1.2, "aliases": [], "id": "id-2"},
        ]
        code, payload = self.run_helper("words", "add", "--text", "ansible", "--weight", "2")
        self.assertEqual(code, 0)
        self.assertFalse(payload["created"])
        stored = {entry["text"]: entry for entry in self.state.word_list()}
        self.assertEqual(sorted(stored), ["Kubergruen", "ansible"])
        self.assertEqual(stored["ansible"]["id"], "id-1")
        self.assertEqual(stored["ansible"]["profile"], "p-1")
        self.assertEqual(stored["ansible"]["weight"], 2)
        self.assertEqual(stored["ansible"]["aliases"], ["alt"])

    def test_a_new_word_carries_only_what_was_given(self):
        code, payload = self.run_helper("words", "add", "--text", "Ritzelwelle")
        self.assertEqual(code, 0)
        self.assertTrue(payload["created"])
        stored = {entry["text"]: entry for entry in self.state.word_list()}
        self.assertEqual(sorted(stored["Ritzelwelle"]), ["aliases", "text"])

    def test_rename_keeps_fields_the_panel_does_not_show(self):
        self.state.words = [
            {"text": "Ansible", "weight": 1.5, "aliases": [], "id": "id-1",
             "profile": "profile-1", "createdAt": "2026-01-01T00:00:00Z"},
            {"text": "Kubergruen", "weight": 1.2, "aliases": ["kube"], "id": "id-2"},
        ]
        code, payload = self.run_helper("words", "update", "--text", "Ansible", "--new-text", "AnsibleX")
        self.assertEqual(code, 0)
        stored = {entry["text"]: entry for entry in self.state.word_list()}
        self.assertEqual(sorted(stored), ["AnsibleX", "Kubergruen"])
        self.assertEqual(stored["AnsibleX"]["id"], "id-1")
        self.assertEqual(stored["AnsibleX"]["profile"], "profile-1")
        self.assertEqual(stored["AnsibleX"]["createdAt"], "2026-01-01T00:00:00Z")
        self.assertEqual(stored["AnsibleX"]["weight"], 1.5)
        self.assertEqual(stored["Kubergruen"]["id"], "id-2")
        self.assertEqual(stored["Kubergruen"]["aliases"], ["kube"])
        self.assertEqual(sorted(payload["items"][0]), ["aliases", "text", "weight"])

    def test_rename_with_new_aliases_keeps_the_stored_id(self):
        self.state.words = [
            {"text": "Ansible", "weight": 1.5, "aliases": ["alt"], "id": "id-1"},
            {"text": "Kubergruen", "weight": 1.2, "aliases": [], "id": "id-2"},
        ]
        code, payload = self.run_helper("words", "update", "--text", "Ansible", "--alias", "neu")
        self.assertEqual(code, 0)
        stored = {entry["text"]: entry for entry in self.state.word_list()}
        self.assertEqual(stored["Ansible"]["id"], "id-1")
        self.assertEqual(stored["Ansible"]["aliases"], ["neu"])

    def test_delete_keeps_the_other_entries_untouched(self):
        self.state.words = [
            {"text": "Ansible", "weight": 1.5, "aliases": [], "id": "id-1"},
            {"text": "Kubergruen", "weight": 1.2, "aliases": ["kube"], "id": "id-2"},
            {"text": "Zahnradpumpe", "weight": 1.0, "aliases": [], "id": "id-3"},
        ]
        code, payload = self.run_helper("words", "delete", "--text", "Kubergruen", "--confirm")
        self.assertEqual(code, 0)
        stored = {entry["text"]: entry for entry in self.state.word_list()}
        self.assertEqual(sorted(stored), ["Ansible", "Zahnradpumpe"])
        self.assertEqual(stored["Ansible"]["id"], "id-1")
        self.assertEqual(stored["Ansible"]["weight"], 1.5)
        self.assertEqual(stored["Zahnradpumpe"]["id"], "id-3")

    def test_an_entry_without_text_is_refused_before_writing(self):
        self.state.words = [
            {"text": "Ansible", "weight": 1.5, "aliases": []},
            {"text": "", "weight": 1.0, "aliases": []},
        ]
        before = [dict(entry) for entry in self.state.words]
        code, payload = self.run_helper("words", "delete", "--text", "Ansible", "--confirm")
        self.assertEqual(code, 5)
        self.assertEqual(payload["kind"], "parse")
        self.assertIn("text", payload["error"])
        self.assertEqual(self.state.words, before)

    def test_leading_dash_values_reach_the_api(self):
        code, payload = self.run_helper("words", "add", "--text=-Test", "--weight=1.2", "--alias=-y")
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        added = next(item for item in payload["items"] if item["text"] == "-Test")
        self.assertEqual(added["aliases"], ["-y"])

        code, payload = self.run_helper("words", "update", "--text=-Test", "--new-text=--zwei")
        self.assertEqual(code, 0)
        texts = [item["text"] for item in payload["items"]]
        self.assertIn("--zwei", texts)
        self.assertNotIn("-Test", texts)

        code, payload = self.run_helper("words", "delete", "--text=--zwei", "--confirm")
        self.assertEqual(code, 0)
        self.assertEqual(payload["deleted"], "--zwei")
        self.assertNotIn("--zwei", [item["text"] for item in self.state.word_list()])

    def test_bad_arguments_never_reach_the_api(self):
        before = len(self.state.requests)
        code, payload = self.run_helper("words", "add", "--text", "   ")
        self.assertEqual(code, 2)
        self.assertEqual(payload["kind"], "usage")
        code, payload = self.run_helper("words", "add", "--text", "Gut", "--weight", "0")
        self.assertEqual(code, 2)
        self.assertEqual(len(self.state.requests), before)

    def test_replacements_stay_read_only(self):
        code, payload = self.run_helper("rules", "list")
        self.assertEqual(code, 0)
        self.assertEqual(payload["count"], 2)
        with self.assertRaises(subprocess.CalledProcessError):
            subprocess.run([sys.executable, FVCTL, "rules", "add"], capture_output=True, check=True)


class WriteVerification(HelperCase):
    """The dictionary follow-up requires honest write-back and no stale replace."""

    def scenario(self, **options):
        server, thread, state = write_scenarios.serve(fake, **options)
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d" % server.server_address[1], state

    def test_same_count_weight_conflict_keeps_the_actual_list(self):
        endpoint, _ = self.scenario(after_write=write_scenarios.change_ansible_weight)
        code, result = self.run_helper("words", "update", "--text=Ansible", "--weight=2.0", endpoint=endpoint)
        self.assertEqual(code, 0)
        self.assertEqual(result["count"], 3)
        self.assertTrue(result["conflict"])
        self.assertIn("weight", result["warning"])
        self.assertEqual(next(row["weight"] for row in result["items"] if row["text"] == "Ansible"), 1.8)

    def test_aliases_still_present_after_a_clear_are_a_conflict(self):
        def restore_alias(words):
            next(word for word in words if word["text"] == "Ansible")["aliases"] = ["ansibel"]

        endpoint, _ = self.scenario(after_write=restore_alias)
        code, result = self.run_helper("words", "update", "--text=Ansible", "--clear-aliases", endpoint=endpoint)
        self.assertEqual(code, 0)
        self.assertTrue(result["conflict"])
        self.assertIn("aliases", result["warning"])
        self.assertEqual(next(row["aliases"] for row in result["items"] if row["text"] == "Ansible"), ["ansibel"])

    def test_swift_float_rounding_does_not_report_a_conflict(self):
        def store_single_precision_weight(words):
            # Swift JSONDecoder and JSONEncoder round-trip this input via Float.
            next(word for word in words if word["text"] == "Ansible")["weight"] = 1.3333334

        endpoint, _ = self.scenario(after_write=store_single_precision_weight)
        code, result = self.run_helper("words", "update", "--text=Ansible", "--weight=1.3333333333", endpoint=endpoint)
        self.assertEqual(code, 0)
        self.assertNotIn("conflict", result)
        self.assertEqual(next(row["weight"] for row in result["items"] if row["text"] == "Ansible"), 1.3333334)

    def test_an_alias_equal_to_the_word_is_normalized_away(self):
        endpoint, _ = self.scenario()
        code, result = self.run_helper("words", "update", "--text=Ansible", "--alias=ANSIBLE",
                                       "--alias=Ansibel", "--alias=ansibel", endpoint=endpoint)
        self.assertEqual(code, 0)
        self.assertNotIn("conflict", result)
        self.assertEqual(next(row["aliases"] for row in result["items"] if row["text"] == "Ansible"), ["ansibel"])

    def test_lost_readback_is_unconfirmed_and_recovery_only_reads(self):
        endpoint, state = self.scenario(drop_readback=True)
        code, result = self.run_helper("words", "update", "--text=Ansible", "--weight=2.0", endpoint=endpoint)
        self.assertNotEqual(code, 0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "readback")
        self.assertIn("unconfirmed", result["error"])
        self.assertNotIn("items", result)
        code, result = self.run_helper("words", "list", endpoint=endpoint)
        self.assertEqual(code, 0)
        self.assertEqual(next(row["weight"] for row in result["items"] if row["text"] == "Ansible"), 2.0)
        self.assertEqual([method for method, _ in state.requests], ["GET", "POST", "GET", "GET"])

    def test_rename_and_delete_refuse_to_replace_a_stale_snapshot(self):
        operations = [("update", "--new-text=Ansible Runner"), ("delete", "--confirm")]
        for command, option in operations:
            with self.subTest(command=command):
                endpoint, state = self.scenario(after_first_read=write_scenarios.change_ansible_weight)
                code, result = self.run_helper("words", command, "--text=Zahnradpumpe", option, endpoint=endpoint)
                self.assertNotEqual(code, 0)
                self.assertFalse(result["ok"])
                self.assertEqual(result["kind"], "conflict")
                self.assertEqual(result["count"], 3)
                self.assertEqual(next(row["weight"] for row in result["items"] if row["text"] == "Ansible"), 1.8)
                self.assertIn("Zahnradpumpe", [row["text"] for row in result["items"]])
                self.assertEqual([method for method, _ in state.requests], ["GET", "GET"])


class ListWarning(unittest.TestCase):
    """A reply whose count disagrees with its own list must reach the panel."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("fvctl_module", FVCTL)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    @staticmethod
    def client_with(payload):
        return type("FakeClient", (), {"get": lambda self, path: payload})()

    def test_a_disagreeing_count_is_a_warning_not_a_failure(self):
        payload = self.module.cmd_words_list(
            self.client_with({"count": 5, "items": [{"text": "Ansible"}]}))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["warning"], "FluidVoice reported count 5 for 1 items")
        self.assertNotIn("total", payload)

    def test_a_matching_count_carries_no_warning(self):
        payload = self.module.cmd_words_list(
            self.client_with({"count": 1, "items": [{"text": "Ansible"}]}))
        self.assertTrue(payload["ok"])
        self.assertNotIn("warning", payload)


class Timeout(unittest.TestCase):
    """A slow or silent endpoint must not hang the panel."""

    def test_slow_endpoint_times_out_with_one_json_line(self):
        server, thread, _state = fake.serve(delay=3.0)
        endpoint = "http://127.0.0.1:%d" % server.server_address[1]
        try:
            completed = subprocess.run([sys.executable, FVCTL, "--endpoint", endpoint, "--timeout", "0.6",
                                        "status"], capture_output=True, text=True, timeout=15)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(completed.returncode, 3)
        payload = json.loads(completed.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["kind"], "timeout")


class ReplacementUpsert(unittest.TestCase):
    """The fake must model the replacement upsert of the pinned FluidVoice
    controller (1.6.15, DictionaryAPIController.swift at bfd81e2): an append
    removes stored entries - and earlier entries of the
    same request - that carry the incoming id or the same replacement text
    under the same case-sensitivity setting, and the surviving incoming
    entries come first. Without this, every test built on the fake would lie
    about what a real append does. Requests go straight to the fake over HTTP,
    because the plugin keeps replacement writes read-only.
    """

    @classmethod
    def setUpClass(cls):
        cls.server, cls.thread, cls.state = fake.serve()
        cls.endpoint = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.state.rules = [
            {"id": "11111111-1111-4111-8111-111111111111",
             "triggers": ["kubegruen"], "replacement": "Kubergruen"},
            {"id": "22222222-2222-4222-8222-222222222222",
             "triggers": ["an sible"], "replacement": "Ansible", "caseSensitive": True},
        ]

    def post_rules(self, payload):
        import urllib.error
        import urllib.request
        request = urllib.request.Request(
            self.endpoint + "/v1/dictionary/replacements",
            data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json",
                     "Host": "127.0.0.1:%d" % fake.DEFAULT_API_PORT})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read().decode("utf-8"))

    def stored_rules(self):
        return [(str(entry.get("id") or ""), str(entry.get("replacement") or ""))
                for entry in self.state.rule_list()]

    def test_an_append_with_the_same_replacement_replaces_the_stored_rule(self):
        # The gap this pins: the fake kept a third rule where the pinned
        # controller keeps two, because "kubergruen" supersedes "Kubergruen".
        code, payload = self.post_rules({"mode": "append", "entries": [
            {"triggers": ["anderer ausloser"], "replacement": "kubergruen"}]})
        self.assertEqual(code, 200)
        self.assertEqual(payload["count"], 2)
        self.assertEqual(payload["items"][0]["replacement"], "kubergruen")
        self.assertTrue(payload["items"][0]["id"])
        self.assertNotIn("11111111-1111-4111-8111-111111111111",
                         [item["id"] for item in payload["items"]])
        self.assertIn(("22222222-2222-4222-8222-222222222222", "Ansible"), self.stored_rules())

    def test_an_append_with_an_existing_id_updates_that_rule(self):
        code, payload = self.post_rules({"entries": [
            {"id": "11111111-1111-4111-8111-111111111111",
             "triggers": ["neu"], "replacement": "Kubergruen Neu"}]})
        self.assertEqual(code, 200)
        self.assertEqual(payload["count"], 2)
        # The id a profile points at survives, and the incoming entry leads.
        self.assertEqual(payload["items"][0]["id"], "11111111-1111-4111-8111-111111111111")
        self.assertEqual(payload["items"][0]["replacement"], "Kubergruen Neu")
        self.assertEqual(payload["items"][1]["id"], "22222222-2222-4222-8222-222222222222")

    def test_one_incoming_rule_removes_the_id_match_and_the_replacement_match(self):
        self.state.rules.append(
            {"id": "33333333-3333-4333-8333-333333333333",
             "triggers": ["zahnrad"], "replacement": "Zahnradpumpe"})
        code, payload = self.post_rules({"entries": [
            {"id": "11111111-1111-4111-8111-111111111111",
             "triggers": ["x"], "replacement": "zahnradpumpe"}]})
        self.assertEqual(code, 200)
        # The id removes the first stored rule, the replacement removes the
        # third; only the case-sensitive second rule survives next to the new one.
        self.assertEqual(payload["count"], 2)
        self.assertEqual(payload["items"][0]["id"], "11111111-1111-4111-8111-111111111111")
        self.assertEqual(payload["items"][0]["replacement"], "zahnradpumpe")
        self.assertEqual(payload["items"][1]["id"], "22222222-2222-4222-8222-222222222222")

    def test_a_case_sensitivity_mismatch_keeps_both_rules(self):
        stored = self.stored_rules()
        code, payload = self.post_rules({"entries": [
            {"triggers": ["x"], "replacement": "ansible"}]})
        self.assertEqual(code, 200)
        # Stored "Ansible" is case-sensitive, the incoming rule is not, so the
        # controller does not match them even though the texts are equal.
        self.assertEqual(payload["count"], 3)
        self.assertEqual(self.stored_rules(),
                         [(payload["items"][0]["id"], "ansible")] + stored)
        code, payload = self.post_rules({"entries": [
            {"triggers": ["y"], "replacement": "ANSIBLE", "caseSensitive": True}]})
        self.assertEqual(code, 200)
        # Both case-sensitive but spelled differently: exact matching keeps both.
        self.assertEqual(payload["count"], 4)
        self.assertIs(payload["items"][0]["caseSensitive"], True)

    def test_matching_triggers_alone_do_not_remove_a_rule(self):
        stored = self.stored_rules()
        code, payload = self.post_rules({"entries": [
            {"triggers": ["kubegruen"], "replacement": "EtwAnderes"}]})
        self.assertEqual(code, 200)
        self.assertEqual(payload["count"], 3)
        self.assertEqual(self.stored_rules(),
                         [(payload["items"][0]["id"], "EtwAnderes")] + stored)

    def test_a_later_entry_in_one_request_removes_an_earlier_one(self):
        code, payload = self.post_rules({"mode": "append", "entries": [
            {"triggers": ["a"], "replacement": "Duplikat"},
            {"triggers": ["b"], "replacement": "duplikat"}]})
        self.assertEqual(code, 200)
        self.assertEqual(payload["count"], 3)
        self.assertEqual(payload["items"][0]["replacement"], "duplikat")

    def test_incoming_entries_come_first(self):
        code, payload = self.post_rules({"entries": [
            {"triggers": ["x"], "replacement": "Neu"}]})
        self.assertEqual(code, 200)
        self.assertEqual(payload["count"], 3)
        self.assertEqual(payload["items"][0]["replacement"], "Neu")
        self.assertEqual([item["id"] for item in payload["items"][1:]],
                         ["11111111-1111-4111-8111-111111111111",
                          "22222222-2222-4222-8222-222222222222"])

    def test_an_omitted_id_gets_an_id_that_is_not_reused(self):
        # The old fake numbered new ids from the current length, so removing a
        # rule made the next id collide with a stored one. A real UUID never does.
        self.state.rules = [
            {"id": "00000000-0000-4000-8000-000000000001",
             "triggers": ["a"], "replacement": "Alpha"},
            {"id": "00000000-0000-4000-8000-000000000002",
             "triggers": ["b"], "replacement": "Beta"},
        ]
        code, payload = self.post_rules({"entries": [
            {"triggers": ["c"], "replacement": "alpha"}]})
        self.assertEqual(code, 200)
        self.assertEqual(payload["count"], 2)
        ids = [item["id"] for item in payload["items"]]
        self.assertEqual(len(ids), len(set(ids)), "ids must stay unique")
        self.assertEqual(ids[1], "00000000-0000-4000-8000-000000000002")
        self.assertNotEqual(ids[0], "00000000-0000-4000-8000-000000000001",
                            "a freed id must not be reused for a new rule")

    def test_replace_mode_with_an_empty_list_clears_the_rules(self):
        code, payload = self.post_rules({"mode": "replace", "entries": []})
        self.assertEqual(code, 200)
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["items"], [])
        self.assertEqual(self.stored_rules(), [])

    def test_an_invalid_entry_is_refused_before_anything_changes(self):
        stored = self.stored_rules()
        for payload in ({"entries": [{"triggers": [], "replacement": "X"}]},
                        {"entries": [{"triggers": ["t"]}]},
                        {"entries": "nicht liste"}):
            with self.subTest(payload=payload):
                code, answer = self.post_rules(payload)
                self.assertEqual(code, 400)
                self.assertIn("error", answer)
                self.assertEqual(self.stored_rules(), stored)


class FakeGuards(unittest.TestCase):
    """The fake must refuse exactly what the app refuses, or tests would lie."""

    @classmethod
    def setUpClass(cls):
        cls.server, cls.thread, _state = fake.serve()
        cls.endpoint = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def request(self, path, headers=None, method="GET"):
        import urllib.error
        import urllib.request
        merged = {"Host": "127.0.0.1:%d" % fake.DEFAULT_API_PORT}
        merged.update(headers or {})
        request = urllib.request.Request(self.endpoint + path, headers=merged, method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read().decode("utf-8"))

    def test_browser_requests_are_refused(self):
        code, payload = self.request("/v1/health", {"Origin": "https://example.com",
                                                   "Host": "127.0.0.1:%d" % fake.DEFAULT_API_PORT})
        self.assertEqual(code, 403)
        self.assertEqual(payload["error"], "Browser requests are not allowed.")

    def test_unknown_host_is_refused(self):
        code, payload = self.request("/v1/health", {"Host": "Test.local:%d" % fake.DEFAULT_API_PORT})
        self.assertEqual(code, 403)
        self.assertEqual(payload["error"], "Host not allowed.")

    def test_unknown_route(self):
        code, payload = self.request("/v1/nope")
        self.assertEqual((code, payload.get("error")), (404, "Route not found."))

    def test_wrong_method_is_rejected(self):
        # The dictionary follow-up found this case was sending another GET.
        code, payload = self.request("/v1/health", method="POST")
        self.assertEqual((code, payload.get("error")), (405, "Method not allowed."))

    def test_invalid_write_body_is_refused_before_changing_state(self):
        import urllib.request
        before = len(self.server.state.word_list())
        request = urllib.request.Request(self.endpoint + "/v1/dictionary/custom-words",
                                         data=b"{", method="POST",
                                         headers={"Content-Type": "application/json",
                                                  "Host": "127.0.0.1:%d" % fake.DEFAULT_API_PORT})
        try:
            urllib.request.urlopen(request, timeout=5)
        except urllib.error.HTTPError as error:
            self.assertEqual(error.code, 400)
        self.assertEqual(len(self.server.state.word_list()), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)