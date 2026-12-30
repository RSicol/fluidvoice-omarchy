#!/usr/bin/env python3
"""The plugin's own behaviour, checked offscreen against the fake API.

The panel's mistakes are quiet ones: a list that shows what was typed instead of
what FluidVoice kept, a delete that skips the confirmation, an endpoint that
falls back to a default instead of the configured one. tests/qml/shell.qml
drives the real BarWidget.qml, FluidVoicePanel.qml and Service.qml through those cases
while this script builds the module links and runs tools/fake-fluidvoice.py
beside it - so no Mac, no tunnel and no real dictionary are involved.

Needs quickshell and Omarchy's qs.Commons / qs.Ui.

    python3 tests/qml_logic.py [--keep]
"""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import write_scenarios

ROOT = Path(__file__).resolve().parents[1]
SHELL_DIR = Path(os.environ.get("OMARCHY_SHELL", "/usr/share/omarchy/shell"))
FAKE = ROOT / "tools" / "fake-fluidvoice.py"
PLUGIN_FILES = ("BarWidget.qml", "FluidVoicePanel.qml", "Service.qml", "Model.js", "FvGlyph.qml", "manifest.json")

# A check that cannot run must fail: a skip that reads as a pass let QML errors
# ship. Both dependencies are hard requirements.
if shutil.which("quickshell") is None:
    raise SystemExit("quickshell is not installed; the plugin's behaviour cannot be checked")
if not SHELL_DIR.is_dir():
    raise SystemExit("Omarchy's shell modules are not at %s; set OMARCHY_SHELL" % SHELL_DIR)
if not FAKE.is_file():
    raise SystemExit("tools/fake-fluidvoice.py is missing")


def load_fake():
    spec = importlib.util.spec_from_file_location("fake_fluidvoice", FAKE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_harness(directory):
    harness = Path(directory)
    for name in PLUGIN_FILES:
        shutil.copy(ROOT / name, harness / name)
    shutil.copytree(ROOT / "i18n", harness / "i18n")
    shutil.copytree(ROOT / "bin", harness / "bin")
    shutil.copytree(ROOT / "icons", harness / "icons")
    (harness / "tools").mkdir()
    shutil.copy(ROOT / "tools" / "fake-watcher.py", harness / "tools" / "fake-watcher.py")
    shutil.copy(ROOT / "tests" / "qml" / "shell.qml", harness / "shell.qml")

    # qs.Commons and qs.Ui resolve against the harness root, so a published
    # checkout never carries a link into /usr/share.
    (harness / "Commons").symlink_to(SHELL_DIR / "Commons")
    shutil.copytree(SHELL_DIR / "Ui", harness / "Ui", symlinks=True)
    # A layer-shell popup cannot map without a compositor, so the plain-Item
    # stand-in with the same property surface takes its place.
    shutil.copy(ROOT / "tests" / "qml" / "KeyboardPanel.qml", harness / "Ui" / "KeyboardPanel.qml")
    return harness


def main(argv):
    fake = load_fake()
    server, _thread, state = fake.serve()
    endpoint = "http://127.0.0.1:%d" % server.server_address[1]
    # The same dictionary and request log with one route refused each: the runs
    # that prove a failed optional read and a failed required read stay apart.
    no_rules, _thread, _same_state = fake.serve(
        refuse_routes=("/v1/dictionary/replacements",), state=state)
    no_rules_endpoint = "http://127.0.0.1:%d" % no_rules.server_address[1]
    no_words, _thread, _same_state = fake.serve(
        refuse_routes=("/v1/dictionary/custom-words",), state=state)
    no_words_endpoint = "http://127.0.0.1:%d" % no_words.server_address[1]
    conflict, _thread, conflict_state = write_scenarios.serve(fake, after_write=write_scenarios.change_ansible_weight)
    unconfirmed, _thread, unconfirmed_state = write_scenarios.serve(fake, drop_readback=True)

    # Offscreen: this checks decisions, not pixels, and runs the same on a build
    # machine. Clearing the display keys keeps GTK's platform theme out of it.
    env = dict(os.environ,
               QT_QPA_PLATFORM="offscreen",
               FLUIDVOICE_TEST_ENDPOINT=endpoint,
               FLUIDVOICE_TEST_ENDPOINT_NO_RULES=no_rules_endpoint,
               FLUIDVOICE_TEST_ENDPOINT_NO_WORDS=no_words_endpoint,
               FLUIDVOICE_TEST_ENDPOINT_CONFLICT="http://127.0.0.1:%d" % conflict.server_address[1],
               FLUIDVOICE_TEST_ENDPOINT_UNCONFIRMED="http://127.0.0.1:%d" % unconfirmed.server_address[1])
    for key in ("WAYLAND_DISPLAY", "DISPLAY", "QT_QPA_PLATFORMTHEME"):
        env.pop(key, None)

    keep = "--keep" in argv
    directory = tempfile.mkdtemp(prefix="fluidvoice-qml-")
    watcher_lines = []
    try:
        harness = build_harness(directory)
        runtime = harness / "runtime"
        runtime.mkdir(mode=0o700)
        env["XDG_RUNTIME_DIR"] = str(runtime)
        # The QML harness injects suggestions through Service's line handler;
        # this fake watcher stays alive so the Accept/Ignore/Dismiss decisions
        # travel over a real Process stdin pipe and can be checked afterwards.
        watcher_log = harness / "watcher.log"
        env["FLUIDVOICE_TEST_WATCHER"] = str(harness / "tools" / "fake-watcher.py")
        env["FLUIDVOICE_TEST_WATCHER_LOG"] = str(watcher_log)

        shell = subprocess.Popen(["quickshell", "-p", str(harness)],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, env=env)
        timer = threading.Timer(45, shell.kill)
        timer.start()
        lines = []
        for line in shell.stdout:
            lines.append(line)
            # The harness prints its own tally; read that instead of waiting for
            # the timeout on every run.
            if re.search(r"qml:\s+(ALL OK|\d+ FAILED)", re.sub(r"\x1b\[[0-9;]*m", "", line)):
                break
        timer.cancel()
        shell.kill()
        shell.wait()
        # Let the fake watcher drain the pipe and write its last decision.
        deadline = time.time() + 2.0
        expected_decisions = [
            "accepted suggestion-add",
            "accepted suggestion-update",
            "ignored suggestion-ignore",
            "dismissed suggestion-dismiss",
            "accepted suggestion-covered",
        ]
        while time.time() < deadline:
            if watcher_log.is_file():
                watcher_lines = watcher_log.read_text(encoding="utf-8").splitlines()
                if all(line in watcher_lines for line in expected_decisions):
                    break
            time.sleep(0.05)
        if watcher_log.is_file():
            watcher_lines = watcher_log.read_text(encoding="utf-8").splitlines()
    finally:
        for instance in (server, no_rules, no_words, conflict, unconfirmed):
            instance.shutdown()
            instance.server_close()
        if keep:
            print("harness kept at %s" % harness)
        else:
            shutil.rmtree(directory, ignore_errors=True)

    output = re.sub(r"\x1b\[[0-9;]*m", "", "".join(lines))
    checks = re.findall(r"qml:\s+(ok|FAIL)\s+(.*?)\s*$", output, re.MULTILINE)
    failed = [name for status, name in checks if status == "FAIL"]

    if not checks:
        print(output[-4000:], file=sys.stderr)
        raise SystemExit("the harness produced no checks")
    if failed:
        print(output[-4000:], file=sys.stderr)
        raise SystemExit("failed: " + "; ".join(failed))
    if "ALL OK" not in output:
        print(output[-4000:], file=sys.stderr)
        raise SystemExit("the harness did not finish")

    expected_decisions = [
        "started",
        "accepted suggestion-add",
        "accepted suggestion-update",
        "ignored suggestion-ignore",
        "dismissed suggestion-dismiss",
        "accepted suggestion-covered",
    ]
    if watcher_lines != expected_decisions:
        print("watcher decisions: %r" % watcher_lines, file=sys.stderr)
        raise SystemExit("the plugin did not send the expected watcher decisions")

    # The route allowlist is checked with the method, so a write to a read-only
    # route cannot hide behind a path that is allowed for GET.
    allowed = {
        ("GET", "/v1/health"),
        ("GET", "/v1/dictionary/custom-words"),
        ("POST", "/v1/dictionary/custom-words"),
        ("GET", "/v1/dictionary/replacements"),
    }
    method_route = ("POST", write_scenarios.WORDS)
    if unconfirmed_state.requests.count(method_route) != 1:
        raise SystemExit("recovering from an unconfirmed write must not send another POST")
    requests = state.requests + conflict_state.requests + unconfirmed_state.requests
    unexpected = {request for request in requests if request not in allowed}
    if unexpected:
        raise SystemExit("the plugin called routes it must not use: %s" % sorted(unexpected))
    if ("POST", "/v1/dictionary/replacements") in requests:
        raise SystemExit("phase 1 reads replacements only, but the plugin wrote them")

    print('{"qml_checks": %d, "failed": 0, "routes": %d}'
          % (len(checks), len({path for _method, path in requests})))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))