#!/usr/bin/env python3
"""The pull-request check runs the documented tests and the merge waits for it.

The workflow is the only place the Arch-only checks (manifest validation, the
offscreen preview renderer and the QML harness) run before a merge, so a
change to its trigger, container or commands must fail here. The documented
commands in README.md and the project setting in .infinitary/settings.json are
held to the same contract.

Run: python3 -B -m unittest discover -s tests
"""

import json
import re
import shlex
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "pr-checks.yml"
SETTINGS = REPO / ".infinitary" / "settings.json"
README = REPO / "README.md"
ARCH_IMAGE = "fluidvoice-arch-ci"


def _run_lines(text):
    """Every shell line of every run: step in a workflow, in order."""
    lines = []
    text_lines = text.splitlines()
    index = 0
    while index < len(text_lines):
        line = text_lines[index]
        match = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", line)
        if not match:
            index += 1
            continue
        indent = len(match.group(1))
        value = match.group(2).strip()
        index += 1
        if value in ("|", "|-", ">", ">-"):
            while index < len(text_lines):
                body = text_lines[index]
                if body.strip() and len(body) - len(body.lstrip()) <= indent:
                    break
                if body.strip():
                    lines.append(body.strip())
                index += 1
            continue
        if value:
            lines.append(value)
    return lines


def _workflow_commands(text):
    """(host, arch) shell argv lists; arch strips the docker run wrapper."""
    host = []
    arch = []
    for line in _run_lines(text):
        if line.startswith("#"):
            continue
        try:
            tokens = shlex.split(line, comments=True)
        except ValueError:
            continue
        if not tokens:
            continue
        if tokens[:2] == ["docker", "run"] and ARCH_IMAGE in tokens:
            arch.append(tokens[tokens.index(ARCH_IMAGE) + 1:])
        else:
            host.append(tokens)
    return host, arch


def _readme_test_commands():
    text = README.read_text()
    start = text.index("## Tests")
    open_fence = text.index("```bash", start)
    body_start = open_fence + len("```bash")
    end = text.index("```", body_start)
    commands = []
    for line in text[body_start:end].splitlines():
        line = line.strip()
        if line:
            commands.append(shlex.split(line, comments=True))
    return commands


def _on_block(text):
    match = re.search(r"^on:\s*\n((?:[ \t]+.*\n?)*)", text, re.MULTILINE)
    return match.group(1) if match else ""


class PullRequestChecksTest(unittest.TestCase):

    def test_workflow_runs_on_every_pull_request(self):
        """The workflow starts for every pull request, without path or branch filters."""
        block = _on_block(WORKFLOW.read_text())
        self.assertRegex(block, r"(?m)^\s+pull_request:\s*$")
        self.assertIsNone(
            re.search(r"(?m)^\s+(?:branches|branches-ignore|paths|paths-ignore):", block),
            "pull_request filters would skip some pull requests",
        )

    def test_workflow_runs_documented_python_and_node_tests(self):
        """Every PR runs the documented Python and Node test commands on the runner."""
        host, _arch = _workflow_commands(WORKFLOW.read_text())
        self.assertIn(
            ["python3", "-B", "-m", "unittest", "discover", "-s", "tests"], host
        )
        self.assertIn(["node", "--test", "tests/model.test.js"], host)

    def test_arch_container_runs_validation_preview_and_qml_harness(self):
        """The Arch container runs manifest validation, the preview render and the QML harness."""
        _host, arch = _workflow_commands(WORKFLOW.read_text())
        self.assertIn(["omarchy", "plugin", "validate", "."], arch)
        self.assertIn(["python3", "tests/render_preview.py"], arch)
        self.assertIn(["python3", "tests/qml_logic.py"], arch)

    def test_arch_image_installs_quickshell_and_pinned_omarchy_shell(self):
        """The container image has quickshell and a pinned Omarchy shell checkout."""
        text = WORKFLOW.read_text()
        self.assertRegex(text, r"(?m)^\s*FROM\s+archlinux:")
        joined = " ".join(line.replace("\\", " ") for line in _run_lines(text))
        pacman = re.search(r"RUN pacman .*?(?= ENV )", joined)
        self.assertIsNotNone(pacman, "Arch image does not install packages")
        for package in ("bash", "jq", "git", "python", "quickshell"):
            self.assertIn(package, pacman.group(0))
        self.assertRegex(
            joined,
            r"omacom/omarchy\.git.*?fetch\b.*?\b[0-9a-f]{40}\b",
            "Omarchy shell modules are not pinned to a commit",
        )
        self.assertRegex(text, r"(?m)^\s*ENV\s+OMARCHY_SHELL=/opt/omarchy/shell\s*$")

    def test_readme_documents_the_commands_the_pr_check_runs(self):
        """Every command in the README Tests block also runs in the PR check."""
        host, arch = _workflow_commands(WORKFLOW.read_text())
        run = host + arch
        documented = _readme_test_commands()
        self.assertTrue(documented)
        for command in documented:
            self.assertIn(command, run)

    def test_project_settings_require_pull_request_checks(self):
        """The repository setting makes the merge wait for passing PR checks."""
        settings = json.loads(SETTINGS.read_text())
        self.assertEqual(
            settings.get("$schema"),
            "https://docs.getinfinitary.com/schemas/project-settings.schema.json",
        )
        self.assertIs(settings.get("requireChecks"), True)
        self.assertEqual(set(settings), {"$schema", "requireChecks"})


if __name__ == "__main__":
    unittest.main()
