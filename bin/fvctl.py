#!/usr/bin/env python3
"""fvctl - talk to a FluidVoice Local API and print one JSON line per call.

The FluidVoice Local API listens on port 47733 on the Mac that runs
FluidVoice (Settings > Experimental > Fluid Server). It has no authentication:
its socket is bound to a wildcard address, so the guards that keep other
machines out are a loopback peer check, a Host-header allowlist and a refusal
of any request carrying an Origin header. This helper keeps all three
promises:

  * it only ever speaks to the endpoint it was given (default loopback),
  * it always sends ``Host: 127.0.0.1:<api-port>`` - the allowlist checks the
    *server* port, so a tunnel forwarding a different local port still works,
  * it never sends an ``Origin`` header, never follows a redirect, never uses a
    proxy, and never shells out.

Only the dictionary and health routes are reachable. Private routes
(/v1/history, /v1/meetings*, /v1/transcribe, /v1/postprocess) are refused in
code before a socket is opened, so they cannot creep in later by accident.

Every call prints exactly one line of compact JSON on stdout:

    {"ok": true, "count": 24, "items": [...]}

Failures print one line too, with ``ok: false`` plus ``kind`` and ``error``,
and exit non-zero. Nothing else is written to stdout, so a caller can always
parse the last (only) line.

Phases: reading words and replacements, and writing words (append is the
default; replace is used only for delete and rename, with the full remaining
list and an immediate read-back). Writing replacements is deliberately not
implemented - ``mode: replace`` on replacements is destructive and awaits an
explicit go-ahead.

Standard library only. No downloads, no subprocesses.
"""

import argparse
import http.client
import json
import socket
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_ENDPOINT = "http://127.0.0.1:47733"
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")
DEFAULT_API_PORT = 47733
DEFAULT_TIMEOUT = 3.0
HEALTH_TIMEOUT = 2.0
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_TERMS = 256
MAX_TEXT_LENGTH = 128
MAX_ALIASES = 32
MAX_WEIGHT = 100.0

HEALTH_PATH = "/v1/health"
WORDS_PATH = "/v1/dictionary/custom-words"
RULES_PATH = "/v1/dictionary/replacements"

# The complete set of routes this helper may call.
ALLOWED_PATHS = frozenset([HEALTH_PATH, WORDS_PATH, RULES_PATH])

# Private or out-of-scope routes. They are absent from ALLOWED_PATHS already;
# naming them separately keeps the refusal explicit and testable, and documents
# why each one is off limits.
DENIED_PATHS = (
    "/v1/history",              # dictation transcripts - private
    "/v1/meetings",             # meeting list - private
    "/v1/meetings/transcript",  # meeting transcript - private
    "/v1/meetings/live",        # live meeting transcript - private
    "/v1/transcribe",           # ships audio to FluidVoice - out of scope
    "/v1/postprocess",          # text rewriting - out of scope
)

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_CONNECTION = 3
EXIT_HTTP = 4
EXIT_PARSE = 5
EXIT_DENY = 6
EXIT_LIMIT = 7
EXIT_NOT_FOUND = 8
EXIT_READBACK = 9
EXIT_CONFLICT = 10


class FvError(Exception):
    """A failure that becomes one JSON line and a non-zero exit code."""

    def __init__(self, kind, message, code, cause=None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.code = code
        self.cause = cause


def _no_proxy_opener():
    """An opener with no proxies and no redirect following."""
    class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            # Returning None makes urllib raise HTTPError for the 3xx instead of
            # silently walking to another host.
            return None

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _RefuseRedirect())


def normalize_path(path):
    return urllib.parse.urlsplit(path).path


def assert_path_allowed(path):
    """Refuse anything outside the three routes this helper may call."""
    clean = normalize_path(path)
    if clean in ALLOWED_PATHS:
        return clean
    for denied in DENIED_PATHS:
        if clean == denied or clean.startswith(denied + "/"):
            raise FvError("deny", "route is not available to this client: %s" % denied, EXIT_DENY)
    raise FvError("deny", "unknown route: %s" % (clean or "<empty>"), EXIT_DENY)


class Client:
    def __init__(self, endpoint=DEFAULT_ENDPOINT, host_header=None, api_port=DEFAULT_API_PORT, timeout=DEFAULT_TIMEOUT):
        self.endpoint = validate_endpoint(endpoint)
        self.api_port = api_port
        self.host_header = host_header or ("127.0.0.1:%d" % api_port)
        self.timeout = timeout
        self._opener = _no_proxy_opener()

    def url_for(self, path):
        return self.endpoint.rstrip("/") + path

    def request(self, method, path, payload=None, timeout=None):
        """One HTTP request, one connection, no redirects, bounded response."""
        path = assert_path_allowed(path)
        data = None
        headers = {
            "Host": self.host_header,
            "Accept": "application/json",
            # No Origin header, ever: FluidVoice refuses browser requests.
        }
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url_for(path), data=data, headers=headers, method=method)
        limit = self.timeout if timeout is None else timeout
        try:
            with self._opener.open(req, timeout=limit) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            body = _read_bounded(error)
            raise FvError("http", describe_http_error(error.code, body), EXIT_HTTP)
        except urllib.error.URLError as error:
            raise FvError("connection", describe_url_error(error.reason, self.endpoint), EXIT_CONNECTION)
        except (socket.timeout, TimeoutError):
            raise FvError("timeout", "FluidVoice did not answer within %ss" % _fmt(limit), EXIT_CONNECTION)
        except (OSError, http.client.HTTPException) as error:
            raise FvError("connection", describe_url_error(error, self.endpoint), EXIT_CONNECTION)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise FvError("parse", "FluidVoice answered with more than %d bytes" % MAX_RESPONSE_BYTES, EXIT_PARSE)
        return parse_json(raw)

    def get(self, path, timeout=None):
        return self.request("GET", path, None, timeout)


def _fmt(seconds):
    return ("%g" % seconds)


def _read_bounded(error):
    try:
        return error.read(MAX_RESPONSE_BYTES)
    except Exception:  # a broken error body must not mask the error itself
        return b""


def parse_json(raw):
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        raise FvError("parse", "FluidVoice answered with an empty body", EXIT_PARSE)
    try:
        return json.loads(text)
    except ValueError:
        raise FvError("parse", "FluidVoice answered with invalid JSON", EXIT_PARSE)


def describe_http_error(code, body):
    message = ""
    try:
        parsed = json.loads(body.decode("utf-8", "replace"))
        if isinstance(parsed, dict):
            message = str(parsed.get("error") or "")
    except Exception:
        message = ""
    if code == 403 and "Browser" in message:
        message = "FluidVoice refused a browser request (Origin header); this client sends none"
    elif code == 403:
        message = ("FluidVoice refused the Host header. %s" % (message or "Host not allowed.")).strip()
    elif code == 404:
        message = "FluidVoice has no such route here (version too old?): %s" % (message or "not found")
    elif code == 405:
        message = "FluidVoice rejected the HTTP method"
    elif 500 <= code:
        message = "FluidVoice failed with HTTP %d%s" % (code, (": " + message) if message else "")
    else:
        message = "HTTP %d%s" % (code, (": " + message) if message else "")
    return message


def describe_url_error(reason, endpoint):
    text = str(reason or "")
    lowered = text.lower()
    if "refused" in lowered:
        return "connection refused by %s - is the FluidVoice tunnel running?" % endpoint
    if "timed out" in lowered:
        return "connection to %s timed out" % endpoint
    if "not known" in lowered or "resolve" in lowered:
        return "cannot resolve %s" % endpoint
    return "cannot reach %s%s" % (endpoint, (": " + text) if text else "")


def validate_endpoint(endpoint):
    """Accept a loopback endpoint only.

    The Local API has no authentication, so this client never becomes a way to
    reach it from elsewhere: a typo in the settings fails here instead of
    shipping the request to another machine.
    """
    value = str(endpoint or "").strip()
    if not value:
        raise FvError("usage", "endpoint is empty", EXIT_USAGE)
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FvError("usage", "endpoint must be an http(s) URL: %s" % value, EXIT_USAGE)
    if parts.query or parts.fragment:
        raise FvError("usage", "endpoint must not carry a query or fragment: %s" % value, EXIT_USAGE)
    if parts.hostname not in LOOPBACK_HOSTS:
        raise FvError("usage", "endpoint must be loopback (%s): %s"
                      % (", ".join(LOOPBACK_HOSTS), parts.hostname), EXIT_USAGE)
    return value


# --------------------------------------------------------------------------
# payload shaping and validation
# --------------------------------------------------------------------------

def clean_text(value, field="text"):
    text = " ".join(str(value or "").split())
    if not text:
        raise FvError("usage", "%s must not be empty" % field, EXIT_USAGE)
    if len(text) > MAX_TEXT_LENGTH:
        raise FvError("usage", "%s is longer than %d characters" % (field, MAX_TEXT_LENGTH), EXIT_USAGE)
    return text


def clean_aliases(values):
    seen = []
    result = []
    for raw in values or []:
        alias = " ".join(str(raw or "").split())
        if not alias:
            continue
        if len(alias) > MAX_TEXT_LENGTH:
            raise FvError("usage", "an alias is longer than %d characters" % MAX_TEXT_LENGTH, EXIT_USAGE)
        key = alias.lower()
        if key in seen:
            continue
        seen.append(key)
        result.append(alias)
    if len(result) > MAX_ALIASES:
        raise FvError("usage", "at most %d aliases per word" % MAX_ALIASES, EXIT_USAGE)
    return result


def clean_weight(value):
    if value is None:
        return None
    try:
        weight = float(value)
    except (TypeError, ValueError):
        raise FvError("usage", "weight must be a number", EXIT_USAGE)
    if weight != weight or weight in (float("inf"), float("-inf")):
        raise FvError("usage", "weight must be a finite number", EXIT_USAGE)
    if weight <= 0 or weight > MAX_WEIGHT:
        raise FvError("usage", "weight must be greater than 0 and at most %g" % MAX_WEIGHT, EXIT_USAGE)
    return weight


def raw_word_items(payload):
    """FluidVoice's own entries, validated and left exactly as they arrived.

    A rename or a delete has to write the whole list back, so every field the
    app stores per word - its id, timestamps, whatever a learned profile points
    at - must travel with it. An entry this helper cannot read is refused here
    rather than dropped, because dropping it would quietly delete it.
    """
    if not isinstance(payload, dict):
        raise FvError("parse", "FluidVoice did not answer with an object", EXIT_PARSE)
    items = payload.get("items")
    if not isinstance(items, list):
        raise FvError("parse", "FluidVoice answered without an item list", EXIT_PARSE)
    result = []
    for raw in items:
        if not isinstance(raw, dict):
            raise FvError("parse", "a custom word entry is not an object", EXIT_PARSE)
        if not str(raw.get("text") or "").strip():
            raise FvError("parse", "a custom word entry has no text", EXIT_PARSE)
        result.append(raw)
    count = payload.get("count")
    if isinstance(count, int) and count != len(result):
        # A count that disagrees with its own list is a warning, not a failure.
        return result, {"count": count}
    return result, {}


def display_items(items):
    """The list reduced to the fields this helper reports."""
    result = []
    for raw in items:
        entry = {"text": str(raw.get("text") or "")}
        if raw.get("weight") is not None:
            entry["weight"] = raw.get("weight")
        aliases = raw.get("aliases")
        if isinstance(aliases, list):
            entry["aliases"] = [str(a) for a in aliases]
        result.append(entry)
    return result


def find_word(items, text):
    wanted = str(text).strip().lower()
    for index, entry in enumerate(items):
        if str(entry.get("text") or "").strip().lower() == wanted:
            return index
    return -1


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_status(client):
    health = client.get(HEALTH_PATH, timeout=HEALTH_TIMEOUT)
    if not isinstance(health, dict):
        raise FvError("parse", "health answer is not an object", EXIT_PARSE)
    if str(health.get("status") or "") != "ok":
        raise FvError("http", "FluidVoice reports status %r" % health.get("status"), EXIT_HTTP)
    return {
        "ok": True,
        "endpoint": client.endpoint,
        "version": str(health.get("version") or ""),
        "api": "fluidvoice-local-api",
    }


def count_warning(items, extra):
    """The warning for a reply whose own count disagrees with its item list."""
    if extra.get("count") is None:
        return None
    return "FluidVoice reported count %s for %d items" % (extra.get("count"), len(items))


def word_list_result(items, extra):
    result = {"ok": True, "count": len(items), "limit": MAX_TERMS, "items": display_items(items)}
    warning = count_warning(items, extra)
    if warning is not None:
        result["warning"] = warning
    return result


def cmd_words_list(client):
    return word_list_result(*raw_word_items(client.get(WORDS_PATH)))


def cmd_rules_list(client):
    payload = client.get(RULES_PATH)
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise FvError("parse", "FluidVoice answered without a replacement list", EXIT_PARSE)
    items = []
    for raw in payload["items"]:
        if not isinstance(raw, dict):
            continue
        triggers = raw.get("triggers")
        replacement = str(raw.get("replacement") or "")
        if not replacement:
            continue
        item = {
            "triggers": [str(t) for t in triggers] if isinstance(triggers, list) else [],
            "replacement": replacement,
        }
        if raw.get("id"):
            item["id"] = str(raw.get("id"))
        if raw.get("caseSensitive") is not None:
            item["caseSensitive"] = raw.get("caseSensitive") is True
        items.append(item)
    return {"ok": True, "count": len(items), "items": items}


def _alias_keys(aliases):
    return {alias.strip().lower() for alias in aliases or [] if alias.strip()}


def _weight_matches(actual, expected):
    # FluidVoice decodes and stores Swift Float, not Double.
    return (type(actual) in (float, int) and 0 <= actual <= MAX_WEIGHT
            and struct.pack("!f", actual) == struct.pack("!f", expected))


def _read_back(client, expect_count, expect_text=None, expect_weight=None,
               expect_aliases=None, expect_absent=None):
    try:
        items, extra = raw_word_items(client.get(WORDS_PATH))
    except FvError as error:
        raise FvError("readback", "Write unconfirmed. Refresh before trying again. Details: " + error.message,
                      EXIT_READBACK, cause=error.kind) from error

    result = word_list_result(items, extra)
    result["readback"] = True
    conflicts = []
    if len(items) != expect_count:
        conflicts.append("expected %d words, FluidVoice now has %d" % (expect_count, len(items)))
    if expect_text is not None:
        index = find_word(items, expect_text)
        if index < 0:
            conflicts.append("the requested word is missing")
        else:
            actual = result["items"][index]
            if actual["text"] != expect_text:
                conflicts.append("the stored text differs")
            if expect_weight is not None and not _weight_matches(actual.get("weight"), expect_weight):
                conflicts.append("the stored weight differs")
            if expect_aliases is not None:
                # FluidVoice discards aliases equal to the word itself.
                expected_aliases = _alias_keys(expect_aliases) - {expect_text.lower()}
                if _alias_keys(actual.get("aliases")) != expected_aliases:
                    conflicts.append("the stored aliases differ")
    if expect_absent is not None and find_word(items, expect_absent) >= 0:
        conflicts.append("the old word is still present")
    if conflicts:
        result["conflict"] = True
        if "warning" in result:
            conflicts.append(result["warning"])
        result["warning"] = "FluidVoice read-back: " + "; ".join(conflicts) + "."
    return result


def _post_words(client, mode, entries):
    client.request("POST", WORDS_PATH, {"mode": mode, "entries": entries})


def _replace_words(client, before, replacement):
    # Compare raw entries so a change to an id or other hidden field also blocks
    # the rewrite. This narrows the race; it is not a server-side precondition.
    current, extra = raw_word_items(client.get(WORDS_PATH))
    if current != before:
        return dict(word_list_result(current, extra), ok=False, kind="conflict", conflict=True,
                    error="The list changed before writing. No changes were sent; review the refreshed list.")
    _post_words(client, "replace", replacement)
    return None


def cmd_words_add(client, args):
    text = clean_text(args.text)
    weight = clean_weight(args.weight)
    aliases = clean_aliases(args.alias)

    before, _ = raw_word_items(client.get(WORDS_PATH))
    existing = find_word(before, text)
    if existing < 0 and len(before) >= MAX_TERMS:
        raise FvError("limit", "FluidVoice allows at most %d custom words and the list is full" % MAX_TERMS, EXIT_LIMIT)

    # append is the API's default and its upsert: the same text (case-insensitive)
    # is removed and re-appended, so adding an existing word rewrites it - and
    # that rewrite starts from what the app stored, not from a bare entry, so the
    # fields this helper does not show survive.
    entry = dict(before[existing]) if existing >= 0 else {}
    entry["text"] = text
    if weight is not None:
        entry["weight"] = weight
    if aliases:
        entry["aliases"] = aliases
    _post_words(client, "append", [entry])
    expected = len(before) if existing >= 0 else len(before) + 1
    result = _read_back(client, expected, expect_text=text, expect_weight=weight, expect_aliases=aliases or None)
    if not result.get("conflict"):
        result["created"] = existing < 0
    return result, EXIT_OK


def cmd_words_update(client, args):
    old_text = clean_text(args.text)
    new_text = clean_text(args.new_text) if args.new_text else old_text
    weight = clean_weight(args.weight)
    aliases = clean_aliases(args.alias) if args.alias else None

    before, _ = raw_word_items(client.get(WORDS_PATH))
    index = find_word(before, old_text)
    if index < 0:
        result = {
            "ok": False,
            "kind": "notfound",
            "error": "no custom word matches %r" % old_text,
            "count": len(before),
            "items": display_items(before),
        }
        return result, EXIT_NOT_FOUND

    current = before[index]
    # Only the fields the user changed are replaced; everything else the app
    # stores for this word travels back untouched.
    entry = dict(current)
    entry["text"] = new_text
    weight_value = weight if weight is not None else current.get("weight")
    if weight_value is not None:
        entry["weight"] = weight_value
    if args.clear_aliases:
        entry.pop("aliases", None)
    elif aliases is not None:
        entry["aliases"] = aliases

    renamed = new_text.lower() != current["text"].lower()
    if not renamed:
        # Same word (a case-only edit included), new weight/aliases: append's
        # upsert rewrites it in place and leaves every other entry untouched.
        _post_words(client, "append", [entry])
    else:
        if find_word(before, new_text) >= 0:
            raise FvError("usage", "a different word already uses %r" % new_text, EXIT_USAGE)
        # A rename cannot be expressed as an upsert: the old text would survive.
        # Write the whole list with just that one entry replaced, then read back.
        updated = list(before)
        updated[index] = entry
        conflict = _replace_words(client, before, updated)
        if conflict is not None:
            return conflict, EXIT_CONFLICT

    result = _read_back(client, len(before), expect_text=new_text, expect_weight=weight,
                        expect_aliases=[] if args.clear_aliases else aliases,
                        expect_absent=current["text"] if renamed else None)
    if renamed and not result.get("conflict"):
        result["renamedFrom"] = current["text"]
    return result, EXIT_OK


def cmd_words_delete(client, args):
    text = clean_text(args.text)
    if not args.confirm:
        raise FvError("usage", "deleting a word rewrites the whole list; pass --confirm once the user confirmed", EXIT_USAGE)

    before, _ = raw_word_items(client.get(WORDS_PATH))
    index = find_word(before, text)
    if index < 0:
        result = {
            "ok": False,
            "kind": "notfound",
            "error": "no custom word matches %r" % text,
            "count": len(before),
            "items": display_items(before),
        }
        return result, EXIT_NOT_FOUND

    remaining = [entry for position, entry in enumerate(before) if position != index]
    conflict = _replace_words(client, before, remaining)
    if conflict is not None:
        return conflict, EXIT_CONFLICT
    result = _read_back(client, len(remaining), expect_absent=text)
    if not result.get("conflict"):
        result["deleted"] = before[index]["text"]
    return result, EXIT_OK


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="fvctl.py",
        description="FluidVoice Local API client: one JSON line per call.",
    )
    parser.add_argument("--endpoint", default=None, help="base URL (default %s, or $FLUIDVOICE_API)" % DEFAULT_ENDPOINT)
    parser.add_argument("--api-port", type=int, default=DEFAULT_API_PORT,
                        help="port FluidVoice listens on, used for the Host header (default %d)" % DEFAULT_API_PORT)
    parser.add_argument("--host-header", default=None,
                        help="override the Host header (default 127.0.0.1:<api-port>)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="per-request timeout in seconds (default %g)" % DEFAULT_TIMEOUT)

    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="health and version of the FluidVoice Local API")

    words = commands.add_parser("words", help="custom words (own vocabulary)")
    words_commands = words.add_subparsers(dest="words_command", required=True)
    words_commands.add_parser("list", help="read the custom words")

    add = words_commands.add_parser("add", help="add a word (append; an existing text is rewritten)")
    add.add_argument("--text", required=True)
    add.add_argument("--weight", default=None)
    add.add_argument("--alias", action="append", default=[])

    update = words_commands.add_parser("update", help="change a word's text, weight or aliases")
    update.add_argument("--text", required=True, help="the word as it is now")
    update.add_argument("--new-text", default=None)
    update.add_argument("--weight", default=None)
    update.add_argument("--alias", action="append", default=[])
    update.add_argument("--clear-aliases", action="store_true")

    delete = words_commands.add_parser("delete", help="delete a word (needs --confirm)")
    delete.add_argument("--text", required=True)
    delete.add_argument("--confirm", action="store_true")

    rules = commands.add_parser("rules", help="instant replacements (read-only in this version)")
    rules_commands = rules.add_subparsers(dest="rules_command", required=True)
    rules_commands.add_parser("list", help="read the replacements")

    return parser


def dispatch(client, args):
    if args.command == "status":
        return cmd_status(client), EXIT_OK
    if args.command == "words":
        if args.words_command == "list":
            return cmd_words_list(client), EXIT_OK
        if args.words_command == "add":
            return cmd_words_add(client, args)
        if args.words_command == "update":
            return cmd_words_update(client, args)
        if args.words_command == "delete":
            return cmd_words_delete(client, args)
    if args.command == "rules" and args.rules_command == "list":
        return cmd_rules_list(client), EXIT_OK
    raise FvError("usage", "nothing to do", EXIT_USAGE)


def emit(payload):
    sys.stdout.write(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main(argv=None):
    args = build_parser().parse_args(argv)
    endpoint = args.endpoint or str(_env("FLUIDVOICE_API") or DEFAULT_ENDPOINT)
    client = None
    try:
        client = Client(endpoint=endpoint, host_header=args.host_header, api_port=args.api_port, timeout=args.timeout)
        payload, code = dispatch(client, args)
    except FvError as error:
        payload = {"ok": False, "kind": error.kind, "error": error.message}
        if error.cause is not None:
            payload["cause"] = error.cause
        if client is not None:
            payload["endpoint"] = client.endpoint
        emit(payload)
        return error.code
    emit(payload)
    return code


def _env(name):
    import os
    return os.environ.get(name)


if __name__ == "__main__":
    sys.exit(main())