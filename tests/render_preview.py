#!/usr/bin/env python3
"""Renders preview.png from the plugin's real panel QML.

The panel is shown on the shell's popup card above a bar strip, filled with
words from tools/fake-fluidvoice.py - invented words, never a real dictionary.
Only the layer-shell window is replaced by a plain Item (tests/qml/
KeyboardPanel.qml): a popup cannot map without a compositor, and this runs
offscreen.

    python3 tests/render_preview.py [preview.png]

Needs quickshell and Omarchy's shell modules, like tests/qml_logic.py.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import qml_logic  # noqa: E402  (builds the same harness and starts the fake)

ROOT = Path(__file__).resolve().parents[1]


def main(argv):
    target = Path(argv[0]).resolve() if argv else ROOT / "preview.png"
    fake = qml_logic.load_fake()
    server, _thread, _state = fake.serve()
    endpoint = "http://127.0.0.1:%d" % server.server_address[1]

    env = dict(os.environ, QT_QPA_PLATFORM="offscreen",
               FLUIDVOICE_TEST_ENDPOINT=endpoint,
               FLUIDVOICE_PREVIEW_PATH=str(target))
    for key in ("WAYLAND_DISPLAY", "DISPLAY", "QT_QPA_PLATFORMTHEME"):
        env.pop(key, None)

    directory = tempfile.mkdtemp(prefix="fluidvoice-preview-")
    try:
        harness = qml_logic.build_harness(directory)
        # The panel resolves its helper from this, exactly as the bar widget
        # resolves its own directory at runtime.
        env["FLUIDVOICE_PLUGIN_DIR"] = str(harness)
        shutil.copy(ROOT / "tests" / "qml" / "preview.qml", harness / "shell.qml")
        runtime = harness / "runtime"
        runtime.mkdir(mode=0o700)
        env["XDG_RUNTIME_DIR"] = str(runtime)
        # Quickshell has no way to exit itself, so read until the harness says
        # it saved the image and then stop it.
        shell = subprocess.Popen(["quickshell", "-p", str(harness), "--no-color"],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, env=env)
        timer = threading.Timer(45, shell.kill)
        timer.start()
        lines = []
        for line in shell.stdout:
            lines.append(line)
            if re.search(r"qml:\s+(saved|FAIL)", re.sub(r"\x1b\[[0-9;]*m", "", line)):
                break
        timer.cancel()
        shell.kill()
        shell.wait()
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(directory, ignore_errors=True)

    output = re.sub(r"\x1b\[[0-9;]*m", "", "".join(lines))
    if "FAIL" in output:
        print(output[-3000:], file=sys.stderr)
        raise SystemExit("the harness reported a failure")
    if "saved" not in output:
        print(output[-3000:], file=sys.stderr)
        raise SystemExit("the harness did not save %s" % target)
    if not target.is_file():
        print(output[-3000:], file=sys.stderr)
        raise SystemExit("the harness reported a save but %s is missing" % target)
    print('{"preview": "%s", "bytes": %d}' % (target, target.stat().st_size))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))