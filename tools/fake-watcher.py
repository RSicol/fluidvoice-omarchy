#!/usr/bin/env python3
"""Stands in for bin/fvcorrect.py in the offscreen QML harness.

It never reads the accessibility bus or Voxtype: suggestions are injected into
Service.qml directly by the harness. Its only job is to stay alive with stdin
open and append every decision the plugin sends to the log named by
FLUIDVOICE_TEST_WATCHER_LOG, so the test can prove the plugin started a watcher
and wrote its Accept, Ignore and Dismiss choices back to it.
"""

import json
import os
import sys

LOG = os.environ.get("FLUIDVOICE_TEST_WATCHER_LOG", "")


def log(line):
    if not LOG:
        return
    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()


log("started")
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    try:
        payload = json.loads(line)
    except ValueError:
        log("invalid")
        continue
    if isinstance(payload, dict) and payload.get("type") == "decision":
        log("%s %s" % (payload.get("outcome"), payload.get("id")))
    else:
        log("other")
