#!/usr/bin/env python3
"""fake-fluidvoice - a stand-in for the FluidVoice Local API, no Mac needed.

It answers the routes the plugin uses and refuses everything the same way the
real app does, so the panel, the helper and the tests can run on any machine:

  * only loopback peers are served (bind 127.0.0.1),
  * the Host header must be 127.0.0.1:<api-port> (or localhost/[::1]),
  * any request carrying an Origin header is refused as a browser request,
  * unknown routes answer 404, a wrong method answers 405,
  * a write body is validated before it is applied, like the real controller,
  * a replacement append is an upsert, like the FluidVoice 1.6.15 controller:
    it removes stored rules carrying the incoming id or the same replacement
    text under the same case-sensitivity setting, and the incoming rules lead.

Every word and rule below is invented. Nothing here is copied from a real
FluidVoice dictionary.

Standalone use (development without the Mac):

    python3 tools/fake-fluidvoice.py --port 47833
    FLUIDVOICE_API=http://127.0.0.1:47833 bin/fvctl.py status

Test use: import the module and call ``serve()``; it binds an ephemeral port and
returns the server plus the request log, so a test can assert which routes were
touched.

Standard library only.
"""

import argparse
import json
import os
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_API_PORT = 47733
MAX_TERMS = 256
MAX_BODY_BYTES = 1024 * 1024

FAKE_WORDS = [
    {"text": "Ansible", "weight": 1.5, "aliases": ["ansibel"]},
    {"text": "Kubergruen", "weight": 1.2, "aliases": ["kubergrün"]},
    {"text": "Zahnradpumpe", "weight": 1.0, "aliases": []},
]

FAKE_RULES = [
    {"id": "11111111-1111-4111-8111-111111111111", "triggers": ["kubegruen"], "replacement": "Kubergruen"},
    {"id": "22222222-2222-4222-8222-222222222222", "triggers": ["an sible"], "replacement": "Ansible", "caseSensitive": True},
]

FAKE_HISTORY = {"count": 0, "items": []}
FAKE_MEETINGS = {"count": 0, "items": []}


class State:
    """Dictionary state behind a lock, serialized the way FluidVoice does."""

    def __init__(self, words=None, rules=None):
        self.lock = threading.Lock()
        self.words = [dict(entry) for entry in (words if words is not None else FAKE_WORDS)]
        self.rules = [dict(entry) for entry in (rules if rules is not None else FAKE_RULES)]
        self.requests = []
        self.rule_id_number = 0

    def record(self, method, path):
        with self.lock:
            self.requests.append((method, path))

    def touched(self, path):
        with self.lock:
            return any(requested == path for _, requested in self.requests)

    # -- custom words -------------------------------------------------------

    def word_list(self):
        with self.lock:
            return [normalize_entry(entry) for entry in self.words]

    def write_words(self, payload):
        """Apply an append/replace payload; raises ValueError for bad input."""
        mode, entries = parse_write_payload(payload, "custom words")
        with self.lock:
            if mode == "replace":
                self.words = []
            for entry in entries:
                text = str(entry.get("text") or "").strip()
                if not text:
                    raise ValueError("Invalid custom words payload: every entry needs a text")
                # Everything the caller sent is stored, like the real controller:
                # fields this fake does not know (an id, timestamps) survive.
                item = dict(entry)
                item["text"] = text
                if entry.get("weight") is not None:
                    try:
                        item["weight"] = float(entry["weight"])
                    except (TypeError, ValueError):
                        raise ValueError("Invalid custom words payload: weight must be a number")
                aliases = entry.get("aliases")
                if aliases is not None:
                    if not isinstance(aliases, list):
                        raise ValueError("Invalid custom words payload: aliases must be a list")
                    item["aliases"] = normalize_aliases(aliases, text)
                # The real store drops a case-insensitive duplicate, then appends.
                self.words = [existing for existing in self.words
                              if str(existing.get("text") or "").lower() != text.lower()]
                self.words.append(item)
            if len(self.words) > MAX_TERMS:
                raise ValueError("Invalid custom words payload: at most %d terms" % MAX_TERMS)
            return [normalize_entry(entry) for entry in self.words]

    def add_concurrent_word(self):
        """Simulate the Mac app writing while a request is in flight."""
        with self.lock:
            self.words.append({"text": "Nebenlaeufig", "weight": 1.0, "aliases": []})

    # -- replacements -------------------------------------------------------

    def rule_list(self):
        with self.lock:
            return [normalize_rule(entry) for entry in self.rules]

    def write_rules(self, payload):
        mode, entries = parse_write_payload(payload, "replacement")
        with self.lock:
            if mode == "replace":
                self.rules = []
            incoming = []
            for entry in entries:
                replacement = str(entry.get("replacement") or "").strip()
                triggers = entry.get("triggers")
                if not replacement or not isinstance(triggers, list) or not triggers:
                    raise ValueError("Invalid replacement payload: triggers and replacement are required")
                item = {
                    "triggers": [str(trigger).strip() for trigger in triggers if str(trigger).strip()],
                    "replacement": replacement,
                }
                if entry.get("caseSensitive") is not None:
                    item["caseSensitive"] = entry["caseSensitive"] is True
                incoming_id = str(entry["id"]) if entry.get("id") else None
                # The pinned 1.6.15 controller upserts on append: the incoming
                # rule removes stored entries, and earlier entries of the same
                # request, that carry its id or the same replacement text under
                # the same case-sensitivity setting (DictionaryAPIController.swift
                # at bfd81e2). An id a profile points at survives
                # when the incoming rule carries it.
                self.rules = [existing for existing in self.rules
                              if not rule_superseded(existing, incoming_id, item)]
                incoming = [earlier for earlier in incoming
                            if not rule_superseded(earlier, incoming_id, item)]
                item["id"] = incoming_id if incoming_id is not None else self._next_rule_id(incoming)
                incoming.append(item)
            # The controller prepends the surviving incoming entries.
            self.rules = incoming + self.rules
            return [normalize_rule(entry) for entry in self.rules]

    def _next_rule_id(self, incoming):
        # Never reuse a number, even a freed one: a real UUID is always fresh,
        # and reusing an id could re-link an orphaned pronunciation profile.
        used = {str(rule.get("id") or "") for rule in self.rules}
        used.update(str(rule.get("id") or "") for rule in incoming)
        while True:
            self.rule_id_number += 1
            candidate = "00000000-0000-4000-8000-%012d" % self.rule_id_number
            if candidate not in used:
                return candidate


def rule_superseded(existing, incoming_id, incoming_item):
    """True when an incoming rule replaces ``existing``.

    The pinned 1.6.15 controller removes a stored entry when the incoming rule
    carries its id, or when both have the same case-sensitivity setting and the
    same replacement text under that setting (DictionaryAPIController.swift at
    bfd81e2). The lower-case comparison stands in for Swift's
    caseInsensitiveCompare; its Unicode edge cases are not modelled.
    """
    if incoming_id is not None and str(existing.get("id") or "") == incoming_id:
        return True
    existing_case_sensitive = bool(existing.get("caseSensitive"))
    incoming_case_sensitive = bool(incoming_item.get("caseSensitive"))
    if existing_case_sensitive != incoming_case_sensitive:
        return False
    existing_text = str(existing.get("replacement") or "")
    incoming_text = str(incoming_item.get("replacement") or "")
    if existing_case_sensitive:
        return existing_text == incoming_text
    return existing_text.lower() == incoming_text.lower()


def normalize_aliases(aliases, word):
    cleaned = {str(alias or "").strip().lower() for alias in aliases}
    return sorted(cleaned - {"", word.lower()})


def normalize_entry(entry):
    result = dict(entry)
    result["text"] = str(entry.get("text") or "")
    result["aliases"] = list(entry.get("aliases") or [])
    return result


def normalize_rule(entry):
    result = {
        "id": str(entry.get("id") or ""),
        "triggers": list(entry.get("triggers") or []),
        "replacement": str(entry.get("replacement") or ""),
    }
    if entry.get("caseSensitive") is not None:
        result["caseSensitive"] = entry["caseSensitive"] is True
    return result


def parse_write_payload(payload, label):
    if not isinstance(payload, (dict, list)):
        raise ValueError("Invalid %s payload: expected an object" % label)
    if isinstance(payload, list):
        return "replace", payload
    mode = str(payload.get("mode") or "append").lower()
    if mode not in ("append", "replace"):
        raise ValueError("Invalid %s payload: mode must be append or replace" % label)
    entries = payload.get("entries")
    if entries is None:
        # A single word without the list wrapper is the API's shorthand.
        if payload.get("text") or payload.get("replacement"):
            return mode, [payload]
        raise ValueError("Invalid %s payload: entries are missing" % label)
    if not isinstance(entries, list):
        raise ValueError("Invalid %s payload: entries must be a list" % label)
    return mode, entries


def host_allowed(host, api_port):
    allowed = (
        "127.0.0.1:%d" % api_port,
        "localhost:%d" % api_port,
        "[::1]:%d" % api_port,
    )
    if host in allowed:
        return True
    if api_port == 80 and host in ("127.0.0.1", "localhost", "[::1]"):
        return True
    return False


ROUTES = {
    "/v1/health": "GET",
    "/v1/history": "GET",
    "/v1/meetings": "GET",
    "/v1/meetings/transcript": "GET",
    "/v1/meetings/live": "GET",
    "/v1/dictionary/custom-words": "GET",
    "/v1/dictionary/replacements": "GET",
    "/v1/transcribe": "POST",
    "/v1/postprocess": "POST",
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "FakeFluidVoice/1.6.13"
    sys_version = ""

    def log_message(self, fmt, *args):
        if self.server.quiet:
            return
        sys.stderr.write("fake-fluidvoice: " + (fmt % args) + "\n")

    # -- plumbing -----------------------------------------------------------

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def do_PUT(self):
        self.handle_request("PUT")

    def do_DELETE(self):
        self.handle_request("DELETE")

    def do_PATCH(self):
        self.handle_request("PATCH")

    def handle_request(self, method):
        path = urllib.parse.urlsplit(self.path).path
        state = self.server.state
        state.record(method, path)

        if self.server.delay:
            time.sleep(self.server.delay)

        # The three layers of the real service, in the same order.
        origin = self.headers.get("Origin")
        if origin:
            return self.reply(403, {"error": "Browser requests are not allowed."})
        host = str(self.headers.get("Host") or "")
        if not host_allowed(host, self.server.api_port):
            return self.reply(403, {"error": "Host not allowed."})

        expected = ROUTES.get(path)
        if expected is None:
            return self.reply(404, {"error": "Route not found."})
        if method != expected and not (path.startswith("/v1/dictionary/") and method in ("GET", "POST")):
            return self.reply(405, {"error": "Method not allowed."})

        try:
            return self.route(method, path)
        except ValueError as error:
            return self.reply(400, {"error": str(error)})

    def route(self, method, path):
        state = self.server.state
        if path in self.server.refuse_routes:
            return self.reply(404, {"error": "Route not found."})
        if path == "/v1/health":
            return self.reply(200, {"status": "ok", "version": "1.6.13"})
        if path == "/v1/history":
            return self.reply(200, dict(FAKE_HISTORY))
        if path == "/v1/meetings":
            return self.reply(200, dict(FAKE_MEETINGS))
        if path == "/v1/meetings/transcript":
            return self.reply(400, {"error": "Provide a valid meeting UUID in the 'id' query parameter."})
        if path == "/v1/meetings/live":
            return self.reply(200, {"availability": {"state": "unavailable"}})
        if path == "/v1/dictionary/custom-words":
            if method == "GET":
                items = state.word_list()
                return self.reply(200, {"count": len(items), "items": items})
            payload = self.read_json()
            if payload is None:
                return self.reply(400, {"error": "Invalid custom words payload: body is not JSON"})
            items = state.write_words(payload)
            if self.server.mutate_on_post:
                state.add_concurrent_word()
                items = state.word_list()
            return self.reply(200, {"count": len(items), "items": items})
        if path == "/v1/dictionary/replacements":
            if method == "GET":
                items = state.rule_list()
                return self.reply(200, {"count": len(items), "items": items})
            payload = self.read_json()
            if payload is None:
                return self.reply(400, {"error": "Invalid replacement payload: body is not JSON"})
            items = state.write_rules(payload)
            return self.reply(200, {"count": len(items), "items": items})
        if path in ("/v1/transcribe", "/v1/postprocess"):
            self.read_body()
            return self.reply(200, {"text": ""})
        return self.reply(404, {"error": "Route not found."})

    def read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        return self.rfile.read(min(length, MAX_BODY_BYTES))

    def read_json(self):
        body = self.read_body()
        try:
            return json.loads(body.decode("utf-8"))
        except Exception:
            return None

    def reply(self, code, payload):
        body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        # The real server closes every connection after one response.
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True


class FakeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, state, api_port=DEFAULT_API_PORT, delay=0.0,
                 mutate_on_post=False, refuse_routes=(), quiet=True, handler=Handler):
        super().__init__(address, handler)
        self.state = state
        self.api_port = api_port
        self.delay = delay
        self.mutate_on_post = mutate_on_post
        self.refuse_routes = set(refuse_routes)
        self.quiet = quiet


def serve(port=0, host="127.0.0.1", words=None, rules=None, api_port=DEFAULT_API_PORT,
          delay=0.0, mutate_on_post=False, refuse_routes=(), quiet=True, state=None,
          handler=Handler):
    """Start the fake in a background thread; returns (server, thread, state).

    Passing ``state`` lets another server share one dictionary and one request
    log, so a variant (e.g. one that answers 404 on some routes) works from the
    same data. ``refuse_routes`` makes those paths answer 404, like a FluidVoice
    version that does not serve them.
    """
    if state is None:
        state = State(words=words, rules=rules)
    server = FakeServer((host, port), state, api_port=api_port, delay=delay,
                        mutate_on_post=mutate_on_post, refuse_routes=refuse_routes,
                        quiet=quiet, handler=handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, state


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fake-fluidvoice.py",
                                     description="Stand-in for the FluidVoice Local API (invented data).")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=47833)
    parser.add_argument("--api-port", type=int, default=DEFAULT_API_PORT,
                        help="port the Host header must name (default %d)" % DEFAULT_API_PORT)
    parser.add_argument("--delay", type=float, default=0.0, help="seconds to delay every reply")
    parser.add_argument("--mutate-on-post", action="store_true",
                        help="add a word after every write, to simulate a concurrent app change")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    server, thread, _state = serve(port=args.port, host=args.host, api_port=args.api_port,
                                   delay=args.delay, mutate_on_post=args.mutate_on_post,
                                   quiet=args.quiet)
    host, port = server.server_address[0], server.server_address[1]
    sys.stderr.write("fake-fluidvoice: listening on http://%s:%d (Host must be 127.0.0.1:%d)\n"
                     % (host, port, args.api_port))
    try:
        thread.join()
    except KeyboardInterrupt:
        sys.stderr.write("fake-fluidvoice: stopping\n")
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())