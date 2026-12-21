# LocalDive with the guarded `skydive` launcher

A permanent, fully local setup that lets an agent on this Mac command narrow
GUI tasks through **LocalDive v0.2.5** (Apache-2.0, the open-source Skydive
alternative) driven entirely by the **local Champion model** over oMLX on
loopback. Nothing leaves the machine: no cloud endpoint, no API key, no
microphone, no MCP server. Every run passes fresh positive guards; anything
unclear aborts without input.

This folder holds the versioned sources of the setup:

| File | What it is |
|---|---|
| `skydive` | The guarded launcher. Installed to `~/.local/bin/skydive`. |
| `localdive-champion.toml` | The LocalDive config. Installed to the path `localdive config path` prints (on macOS `~/Library/Application Support/localdive/config.toml`). |
| `RUNBOOK.md` | This document. |

## What is installed, and where

1. **LocalDive v0.2.5**, pinned, installed with
   `uv tool install "localdive[all] @ file://<verified wheel>"` into its own
   isolated tool environment at `~/.local/share/uv/tools/localdive`; the
   command is `~/.local/bin/localdive`. The `all` extra brings the PySide6
   confirmation overlay; the speech extras stay inert because the config keeps
   `listen.mode = "off"` and `reply.voice = false`.
   Pin evidence: release tag `v0.2.5` (annotated tag `9db5cde9…`, commit
   `e05d020…`), release wheel `localdive-0.2.5-py3-none-any.whl` with
   sha256 `3ed239ef14afcf4590550bc8cc012cf0168237aa7d2b42eff1ff1e9e540bd708`
   (matches the digest GitHub publishes for the asset).
2. **Config** copied from `localdive-champion.toml` to the user config path.
   Every model role (brain, eyes, decider) points at
   `mlx-community--Qwen4-35B-A3B-oQ8e-mtp` at `http://127.0.0.1:8000/v1`
   (oMLX, loopback). Safety values: profile `balanced`, planner `decision`,
   `act_min_confidence = 0.6`, `max_steps = 12`, `allow_risky = false`,
   `yolo = false`, `listen.mode = "off"`, `reply.voice = false`.
3. **Launcher** copied to `~/.local/bin/skydive` (mode 755).

macOS grants Screen Recording and Accessibility to the app that starts
LocalDive. Started from an agent shell, that app is the agent's host app; on
this machine both permissions are already granted for it, verified without
prompting (`AXIsProcessTrusted` and `CGPreflightScreenCaptureAccess` both
true, and `localdive doctor` reports them). No new permissions were needed
for this setup. A different host app would need both permissions in System
Settings > Privacy & Security, granted by a person, before any GUI run.

## Using the launcher

```sh
skydive check                                     # all environment guards, changes nothing
skydive run --app TextEdit --goal 'Add the word "MARKER" to the open text document.'
skydive run --app TextEdit --goal '…' --dry-run   # plan only, no input is sent
skydive run --app TextEdit --goal '…' --quiet     # skip the verbose decision log
```

Guards, all fresh and positive, aborting without input on any doubt:

- the installed LocalDive version equals the pin `0.2.5`;
- the config still holds the approved values (every model role on the local
  Champion model over loopback, no API keys, `allow_risky = false`,
  `yolo = false`, `max_steps` within 1..12, `act_min_confidence >= 0.6`,
  `listen.mode = "off"`, `reply.voice = false`);
- oMLX answers on loopback `http://127.0.0.1:8000/v1/models` and lists the
  Champion model;
- the screen session is positively unlocked (`CGSessionCopyCurrentDictionary`);
- the target app is named, running, frontmost and holds an on-screen window;
- the goal is narrow: at most 200 characters, no newlines or control
  characters, no URLs, absolute or home paths, no shell metacharacters or
  `--`, and no word touching sending, submitting, publishing, deleting,
  paying, purchasing, installing, terminals, passwords, cards, system-wide
  commands, sign-in, uploads or downloads (English and German deny list).

Exit codes: `0` success (a run hands over to LocalDive, whose own codes then
apply), `2` usage error, `10` a guard refused the run (reason on stderr).

The launcher never passes `--yolo` and accepts no LocalDive flags of its own.
With no terminal attached it closes stdin, so a risky-action confirmation
cannot hang: LocalDive refuses instead of waiting. With a terminal attached
(in interactive use) the confirmation prompt works normally, and the
confirmation overlay offers the same choice on screen.

Notes for goal authors:

- To be sure a run is model-driven, put the text to type in quotes inside the
  goal (for example `Add the word "MARKER" to the open text document.`).
  Goals without quoted text can route to LocalDive's parser-free instant
  path, which needs no model.
- Activate the target app first (`open -a <App>`); the launcher requires the
  target to be frontmost, because LocalDive types through the keyboard into
  the focused window.
- The JSONL action log stays on this machine under the LocalDive user data
  directory (`actions.jsonl`); it records what happened, and typed text is
  left out of `localdive logs` output.

## Verifying the setup

1. `localdive doctor` — system, Accessibility, controls, mouse and the three
   model roles, all answered by the local Champion model.
2. `skydive check` — every guard passes.
3. `skydive run --app <App> --goal '…' --dry-run` — the plan appears, no
   input is sent.
4. One narrow synthetic run: create a synthetic text document with no
   personal data, open it in the target app, run a quoted goal that types a
   marker, then read the text area's accessibility value to confirm the
   marker arrived (an accessibility read, not a screenshot).
5. Undo the test: restore the document bytes, end the target app, delete the
   synthetic document. The end state matches the start state.

The synthetic verification run was coordinated with the live Champion load:
the model endpoint was health-checked before and after the run, and one small
concurrent generation request succeeded while LocalDive's own model calls
were in flight.

## Undoing the setup

```sh
uv tool uninstall localdive          # removes the pinned tool environment
rm "$HOME/.local/bin/skydive"        # removes the launcher
rm -rf "$HOME/Library/Application Support/localdive"   # config and action log
```

Nothing else is touched: the oMLX service, the firewall, other routing and
the lock settings are unchanged by this setup.

## Known boundaries

- The oMLX endpoint on this machine currently listens on all interfaces. This
  setup changes nothing there; confining it to loopback or hardening it with
  the firewall is a separate decision for the machine's owner.
- Screen text is untrusted data. LocalDive's safety policy checks actions
  against the active window, and this launcher adds its own goal and session
  guards, but narrow goals and inspected logs remain the rule.
- LocalDive is alpha software; the pin and the sha256 above are what make the
  setup reproducible.