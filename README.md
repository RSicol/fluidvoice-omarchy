# FluidVoice dictionary for Omarchy

Edit the **custom words of FluidVoice on a Mac** from the Omarchy bar. The bar
shows an **F** glyph; a click opens a small editor: read, search, add, edit and
delete the words the dictation engine keeps mis-hearing, and list the instant
replacements read-only. It also works when FluidVoice runs on the same machine -
the endpoint is configurable.

![The panel, rendered from this repository's QML](preview.png)

*The screenshot is `tests/render_preview.py` rendering this plugin's own QML
against `tools/fake-fluidvoice.py` at an earlier commit, so it is illustrative of
the layout and the states (its Replacements counter predates the read at panel
open), not someone's dictionary; the panel's hero glyph now also draws its badge
frame. Words shown are invented.*

## What it does

| | |
|---|---|
| Bar icon | F glyph in the bar section you place it in. One health check at shell start decides its state: full strength when FluidVoice answered - also when it answered with a refusal, because the tooltip then says it refuses the request and to check the endpoint and the port - dimmed only when it gave no answer at all, and full strength with a "not checked yet" tooltip before the first check. |
| Panel | Words: search, add (with weight and aliases), edit, delete behind a confirmation. Replacements: read-only list. |
| Writes | Read the list → change it → write it in one go → read it back. The panel always shows the read-back, never its own guess. A count that moved underneath the write is reported as a conflict instead of being ignored. |
| Limits | 256 custom words (the model's own limit), reflected in the counter and enforced before writing. |

**Not in this version:** writing instant replacements, transcription history,
meetings, starting or stopping a recording, model switching. Replacements are
destructive to write (FluidVoice replaces the entire list and their ids must
survive, see below), so they are deliberately read-only for now.

## Requirements

1. **FluidVoice on a Mac, with its Local API enabled**: *Settings › Experimental
   › Fluid Server*. It binds a wildcard socket on port 47733 (on IPv6, so a
   TCP connect from a tailnet or LAN peer does succeed), but it answers only
   loopback peers: a request from any other source address gets no response at
   all (connection reset), while `127.0.0.1` gets an answer. It is therefore
   **effectively loopback-only**, and the peer check - not the bind - is what
   keeps other machines out.
2. **A loopback endpoint on the machine running Omarchy.** On the same Mac
   nothing else is needed. Across machines, forward the port over SSH so the API
   still sees a loopback peer:

   ```bash
   ssh -N -T -l <mac-user> \
     -o ExitOnForwardFailure=yes -o ServerAliveInterval=10 -o ServerAliveCountMax=2 \
     -L 127.0.0.1:47733:127.0.0.1:47733 <mac-host>
   ```

   As a user service (`~/.config/systemd/user/fluidvoice-tunnel.service`):

   ```ini
   [Unit]
   Description=FluidVoice Local API tunnel

   [Service]
   ExecStart=/usr/bin/ssh -N -T -l <mac-user> \
     -o ExitOnForwardFailure=yes -o ConnectTimeout=5 \
     -o ServerAliveInterval=10 -o ServerAliveCountMax=2 \
     -L 127.0.0.1:47733:127.0.0.1:47733 <mac-host>
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=default.target
   ```

   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now fluidvoice-tunnel.service
   ```

   Tunnel and API must agree on the port: FluidVoice answers only to a `Host`
   header naming `127.0.0.1:47733`. If you forward a different local port, set
   "Port FluidVoice listens on" to 47733 in the plugin settings as well - the
   plugin sends exactly that in the header, and the local port it connects to
   stays whatever `baseUrl` says.

3. `python3` on the machine running Omarchy. The plugin's helper uses the
   standard library only; nothing is downloaded or installed.

## Install

```bash
omarchy plugin add https://github.com/RSicol/fluidvoice-omarchy.git --enable
omarchy bar put io.github.rsicol.fluidvoice --after omarchy.indicators
```

`omarchy bar put` decides where the F sits; `--section right` also works, as
does dragging the icon in the bar. Saving `~/.config/omarchy/shell.json`
reloads everything, so a wrong placement is one edit away from fixed.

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
rm -rf ~/.config/omarchy/plugins/io.github.rsicol.fluidvoice
```

Removing the plugin does not touch FluidVoice, its dictionary or the tunnel.

## How it talks to FluidVoice

FluidVoice's Local API has no authentication. Its protection is three-layered:
a loopback **peer** check (the socket itself is bound to a wildcard address, so
this check, not the bind, is what keeps other machines out), a `Host` allowlist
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
  rename, always with the whole list and an immediate read-back.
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

FluidVoice 1.6.13 on macOS (Local API, port 47733), Omarchy 4.5 / `omarchy
4.0.0.alpha`, Quickshell 0.3.2. The API has no discovery route and is not
documented upstream, so the plugin identifies the version through `GET
/v1/health` and reports it in the panel. A different version may answer 404 or
405 on a route; that is shown as an error instead of being retried.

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
it, deletes it behind the confirmation, lists the replacements, and checks that
an open edit form keeps what was typed while the read-backs of a delete, an add
and a manual refresh still land. It needs `quickshell` and Omarchy's shell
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
| `FluidVoicePanel.qml` | The popup: tabs, search, word rows, editor, confirmation |
| `Service.qml` | State and the helper process calls |
| `Model.js` | Reply parsing, filtering, validation, the glyph paths |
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