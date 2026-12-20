# FluidVoice dictionary for Omarchy

Edit the **custom words of FluidVoice on a Mac** from the Omarchy bar. The bar
shows an **F** glyph; a click opens the panel: a category sidebar mirrors
FluidVoice's own areas (Activity, Configure, Use, plus general settings), and
the panel reads, searches, adds, edits and deletes the words the dictation
engine keeps mis-hearing, and lists the instant replacements read-only. The
custom dictionary is the only area FluidVoice's Local API can be read and
written from here - every other area shows an honest "not remotely
configurable today" status instead of fields it cannot reach. It also works
when FluidVoice runs on the same machine - the endpoint is configurable.

![The panel, rendered from this repository's QML](preview.png)

*The screenshot is `tests/render_preview.py` rendering this plugin's own QML
against `tools/fake-fluidvoice.py` at an earlier commit - before the category
sidebar was added - so it is illustrative of the dictionary view and its states
(it shows the two tabs as the full panel), not someone's dictionary and not the
current layout; the panel's hero glyph now also draws its badge frame. Words
shown are invented.*

## What it does

| | |
|---|---|
| Bar icon | F glyph in the bar section you place it in. One health check at shell start decides its state: full strength when FluidVoice answered - also when it answered with a refusal, because the tooltip then says it refuses the request and to check the endpoint and the port - dimmed only when it gave no answer at all, and full strength with a "not checked yet" tooltip before the first check. |
| Panel | A left sidebar lists FluidVoice's areas (Dashboard, History, Stats, Speech and AI, Custom Dictionary, Command Mode, File Transcription, Fluid Meet, General settings). The Custom Dictionary is the editable area: search, add (with weight and aliases), edit, delete behind a confirmation. The other areas show why they are not connected, and where the FluidVoice 1.6.15 source documents the native settings, that information - labelled as source information, never as live values. |
| Review basket | "Review changes" collects what the dictionary forms hold - a half-typed new word, an edit still open, a save on its way - so you can see planned changes before they are applied. It never writes anything by itself. |
| Writes | The panel uses the list FluidVoice returns. A changed count, a missing or lingering word, or a mismatch in edited fields is reported as a conflict; normal alias normalization is not a conflict. If the read-back fails, the panel leaves the last known list in place and asks you to refresh before trying again. |
| Limits | 256 custom words (the model's own limit), reflected in the counter and enforced before writing. |

**Not in this version:** writing instant replacements, and remote access to any
area other than the custom dictionary - transcription history, meetings, stats,
devices, providers, accounts and hotkeys stay on the Mac, and the panel says so
per area instead of pretending. Replacements are destructive to write
(FluidVoice replaces the entire list and their ids must survive, see below), so
they are deliberately read-only for now. The status pages' source information
quotes the FluidVoice 1.6.15 source (commit `bfd81e2`) and describes native
settings the plugin never reads or writes.

## Requirements

1. **FluidVoice on a Mac, with its Local API enabled**: *Settings › Experimental
   › Fluid Server*. The default port is 47733. Use a loopback connection:
   FluidVoice 1.6.15 binds both IPv4 and IPv6 loopback addresses. Version
   1.6.13 was observed binding a wildcard socket but rejecting non-loopback
   peers. Do not rely on a remote TCP connection to the API port itself.
   Source note: in the FluidVoice 1.6.15 source the server reads
   `LocalAPIEnabled` and `LocalAPIPort` at app start (`LocalAPIModels.swift`,
   started from `AppDelegate`), and no visible UI binding for it was found in
   that commit - if the endpoint does not answer, check how your version exposes
   the Fluid Server setting.
2. **A loopback endpoint on the machine running Omarchy.** On the same Mac
   nothing else is needed. Across machines, forward the port over SSH so the API
   still sees a loopback peer:

   ```bash
   ssh -N -T -l <mac-user> \
     -o ExitOnForwardFailure=yes -o ServerAliveInterval=10 -o ServerAliveCountMax=2 \
     -L 127.0.0.1:47833:127.0.0.1:47733 <mac-host>
   ```

   Here 47833 is the port on the Omarchy side and 47733 is the port on the
   FluidVoice side. Set `baseUrl` to `http://127.0.0.1:47833` and leave
   `apiPort` at 47733. The plugin connects to `baseUrl` but uses `apiPort`
   in the `Host` header that FluidVoice checks. If the tunnel drops, restart
   it, then use **Refresh** in the panel. Do not resubmit an unconfirmed
   write until you have read the current dictionary.

   Optional systemd user-service example (`~/.config/systemd/user/fluidvoice-tunnel.service`):

   ```ini
   [Unit]
   Description=FluidVoice Local API tunnel

   [Service]
   ExecStart=/usr/bin/ssh -N -T -l <mac-user> \
     -o ExitOnForwardFailure=yes -o ConnectTimeout=5 \
     -o ServerAliveInterval=10 -o ServerAliveCountMax=2 \
     -L 127.0.0.1:47833:127.0.0.1:47733 <mac-host>
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=default.target
   ```

   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now fluidvoice-tunnel.service
   ```

3. `python3` on the machine running Omarchy. The plugin's helper uses the
   standard library only; nothing is downloaded or installed.

## Install

```bash
omarchy plugin add https://github.com/RSicol/fluidvoice-omarchy.git --enable
omarchy bar move io.github.rsicol.fluidvoice --section right --index 0
```

Run these commands in the Omarchy session. The first adds and enables the
plugin; the second puts it first in the right section. This also works on
versions of the native manager that do not accept `--section` on `plugin add`.
Click **F** to open the dictionary. Drag the installed widget or use `bar move`
to reposition it; `bar put` does not move an already placed widget.

Settings (also in the plugin's entry in `~/.config/omarchy/shell.json`):

| Key | Default | Meaning |
|---|---|---|
| `baseUrl` | `http://127.0.0.1:47733` | Where the Local API is reachable from this machine. Must be loopback. |
| `apiPort` | `47733` | Port FluidVoice itself listens on. Goes into the `Host` header. |
| `python` | `python3` | Interpreter for `bin/fvctl.py`. |
| `refreshIntervalSec` | `30` | Periodic re-read of the word list while the panel is open; the timer pauses while an edit form is on screen. While the panel is closed there is one health check at shell start and nothing else. |

## Remove

```bash
omarchy plugin remove io.github.rsicol.fluidvoice
```

Use the native manager to disable and remove the widget and its installed
checkout. It does not remove a separately configured tunnel or change the
FluidVoice dictionary.

## How it talks to FluidVoice

FluidVoice's Local API has no authentication. Its protection is three-layered:
a loopback **peer** check, a `Host` allowlist
(`127.0.0.1:<port>`, `localhost:<port>`, `[::1]:<port>`) and a refusal of any
request carrying an `Origin` header. The plugin respects all three - it is a
client, nothing more:

- It opens **no listener**, starts no daemon, and speaks only to the configured
  endpoint - a non-loopback endpoint is refused in code, not just discouraged.
  No cloud, no telemetry.
- It sends `Host: 127.0.0.1:<apiPort>` explicitly, no `Origin` header, follows
  no redirect, uses no proxy, and caps every answer at 1 MiB with a 3 s timeout
  (2 s for the health probe).
- It may call **three routes**: `GET /v1/health`, `GET|POST
  /v1/dictionary/custom-words`, `GET /v1/dictionary/replacements`.
- Everything else is refused in code before a socket opens - `/v1/history` and
  `/v1/meetings*` (private transcripts), `/v1/transcribe` and
  `/v1/postprocess`. `tests/test_fvctl.py` and `tests/qml_logic.py` fail if that
  set changes, and the fake API records every route actually requested.
- Words are **data**. They travel as their own `argv` element to the helper;
  nothing is interpolated into a shell, and text shown in shared components
  (tooltips, the confirmation dialog) is stripped of markup first.
- Deleting a word rewrites the whole list, so it always asks first. Adding
  defaults to FluidVoice's `append`; `replace` is used only for a delete or a
  rename, always with the whole list and an immediate read-back. The helper
  reads the full list again just before `replace` and refuses the write if
  any entry changed. FluidVoice's API has no documented atomic precondition;
  another change can still land between that check and the write. A missing
  read-back does not mean the write failed, and the plugin never retries it
  automatically.
- Writing replacements is not implemented: FluidVoice keeps their ids because
  the pronunciation profiles point at them, and a rewrite that loses an id
  orphans a learned profile.

The tunnel itself is the trust boundary: whoever can use it can reach the API,
including its private routes. Keep it on a machine and account you trust, and
keep `baseUrl` pointed at loopback. The plugin never uses or relies on the API
being reachable over the network: every call goes to a loopback endpoint, and a
non-loopback one is refused before a socket opens.

The plugin runs unsandboxed in the Omarchy shell, like every plugin. Its only
external program is `python3` running `bin/fvctl.py`, which is about 600 lines
of standard-library Python in this repository.

## Tested against

The original API compatibility check used FluidVoice 1.6.13 on macOS (Local
API, port 47733). The current automated checks use the fake API, plus the
Omarchy `4.0.0.alpha` CLI for manifest validation and its shell modules with
Quickshell 0.3.2 on Arch Linux for offscreen panel tests. These checks do not prove
installation or removal in a native Omarchy bar, the real FluidVoice SSH
forward, or the optional systemd service.

The API does not provide a discovery route. The plugin reports the version
from `GET /v1/health`; a 404 or 405 on a route is shown instead of retried.

## Tests

```bash
python3 -m unittest discover -s tests -v   # helper against the fake API
node --test tests/model.test.js            # panel logic
omarchy plugin validate .                  # what the shell checks at load time
python3 tests/qml_logic.py                 # real QML, offscreen
python3 tests/render_preview.py            # regenerate preview.png
```

`tests/qml_logic.py` runs `quickshell -p` offscreen against
`tools/fake-fluidvoice.py` and drives the real `BarWidget.qml`,
`FluidVoicePanel.qml` and `Service.qml`: it reads a list, adds a word, renames
it, deletes it behind the confirmation and lists the replacements. It also
checks that the editor keeps the draft on a write conflict or unconfirmed
write, and that Refresh recovers without reposting. It needs `quickshell` and Omarchy's shell
modules and fails (not skips) when either is missing.

`tools/fake-fluidvoice.py` is also useful by hand while developing:

```bash
python3 tools/fake-fluidvoice.py --port 47833
FLUIDVOICE_API=http://127.0.0.1:47833 bin/fvctl.py words list
```

## Layout

| Path | What |
|---|---|
| `manifest.json` | Plugin manifest (`bar-widget`, entry point `BarWidget.qml`) |
| `BarWidget.qml` | Bar icon, tooltip, open/close, hosts the panel |
| `FluidVoicePanel.qml` | The popup: area sidebar, search, word rows, editor, confirmation, review basket and the honest status pages |
| `Service.qml` | State and the helper process calls |
| `Model.js` | Reply parsing, filtering, validation, the area catalog, the review basket, the glyph paths |
| `FvGlyph.qml` | Draws the F badge from those paths |
| `icons/fluidvoice.svg` | The same glyph as SVG, for packaging and docs |
| `bin/fvctl.py` | The only thing that speaks HTTP: one JSON line per call |
| `i18n/` | `en.json`, `de.json` - follows the shell language |
| `tests/`, `tools/` | Helper tests, panel tests, offscreen QML harness, fake API |

## Naming and artwork

The F badge is drawn for this plugin (`FvGlyph.qml` and
`icons/fluidvoice.svg`); it is **not** FluidVoice's app icon, which belongs to
that app. "FluidVoice" is used here to say what the plugin edits.

FluidVoice itself is GPL-3.0 and a separate program; this plugin is an
independent client and is not derived from its source.

## License

MIT, see [LICENSE](LICENSE).