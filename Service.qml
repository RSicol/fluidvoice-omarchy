import QtQuick
import Quickshell
import Quickshell.Io
import "Model.js" as Model

// All network and JSON work for the panel lives in bin/fvctl.py; this service
// only starts it, hands it arguments and publishes the one JSON line it prints.
// Nothing here opens a socket, runs a shell, or interpolates a word into a
// command: every value travels as its own argv element.
Item {
  id: root

  property var settings: ({})
  property string pluginDir: ""

  readonly property string helperPath: pluginDir === "" ? "" : pluginDir + "/bin/fvctl.py"
  readonly property string endpoint: stringSetting("baseUrl", "http://127.0.0.1:47733")
  readonly property int apiPort: intSetting("apiPort", 47733, 1, 65535)
  readonly property string pythonBin: stringSetting("python", "python3")
  readonly property int refreshIntervalSec: intSetting("refreshIntervalSec", 30, 5, 3600)

  // Connection state. reachable is the last answer from /v1/health, not a
  // guess: the icon only claims "connected" after the API said so.
  property bool reachable: false
  property string version: ""
  property bool statusKnown: false
  property bool panelOpen: false

  // Dictionary state, always the read-back from FluidVoice.
  property var words: []
  property int wordLimit: Model.WORD_LIMIT
  property var rules: []
  property bool rulesLoaded: false

  // Failure and progress reporting. errorKind is a stable token the panel
  // translates; errorDetail is the helper's own sentence, kept verbatim so a
  // bug report can quote what FluidVoice or the tunnel actually said. Local
  // validation reasons arrive as tokens too ("word.duplicate"), and the panel
  // translates those the same way.
  property string errorKind: ""
  property string errorDetail: ""
  property string notice: ""
  readonly property bool hasError: errorKind !== ""

  property bool refreshing: false
  property bool writing: false
  // Set by the panel while a row is open in the editor: a background re-read
  // would replace the list under the fields and lose what is typed in them.
  property bool editing: false
  property int writeSeq: 0
  property var _writeQueue: []
  property string _writeKind: ""
  property bool _refreshAfterWrite: false
  property bool _replyWhileEditing: false

  // A reply that arrived while the editor was open is applied once it closes,
  // so the list is never older than the last read for longer than that.
  onEditingChanged: {
    if (!editing && _replyWhileEditing) {
      _replyWhileEditing = false
      refreshWords()
    }
  }

  readonly property bool busy: statusProcess.running || wordsProcess.running
    || rulesProcess.running || writeProcess.running || _writeQueue.length > 0
  readonly property bool canAdd: !writing && !Model.limitReached(words.length, wordLimit)
  // English on purpose: this answers the IPC status() call.
  readonly property string statusText: statusKnown && reachable
    ? "FluidVoice " + version + ", " + words.length + "/" + wordLimit + " custom words"
    : (hasError ? "FluidVoice unreachable: " + errorDetail : "FluidVoice status unknown")

  function stringSetting(name, fallback) {
    var value = settings ? settings[name] : undefined
    if (value === undefined || value === null) return fallback
    var text = String(value).trim()
    return text === "" ? fallback : text
  }

  function intSetting(name, fallback, min, max) {
    var parsed = parseInt(String(stringSetting(name, fallback)), 10)
    if (!isFinite(parsed)) parsed = fallback
    if (parsed < min) parsed = min
    if (parsed > max) parsed = max
    return parsed
  }

  // The Host header names the port FluidVoice itself listens on, so a tunnel
  // forwarding a different local port still passes the app's allowlist.
  function helperCommand(args) {
    return [pythonBin, helperPath,
            "--endpoint", endpoint,
            "--host-header", "127.0.0.1:" + apiPort].concat(args)
  }

  function setOpen(open) {
    panelOpen = open
    if (open) refresh()
  }

  function refresh() {
    if (helperPath === "") {
      setFailure("usage", "bin/fvctl.py is missing next to the plugin")
      return
    }
    if (!statusKnown || !reachable) refreshStatus()
    refreshWords()
  }

  function refreshStatus() {
    if (statusProcess.running) return
    statusProcess.command = helperCommand(["status"])
    statusProcess.running = true
  }

  function refreshWords() {
    if (editing) return
    if (wordsProcess.running) {
      _refreshAfterWrite = true
      return
    }
    refreshing = true
    wordsProcess.command = helperCommand(["words", "list"])
    wordsProcess.running = true
  }

  function refreshRules() {
    if (rulesProcess.running) return
    rulesProcess.command = helperCommand(["rules", "list"])
    rulesProcess.running = true
  }

  function setConnected() {
    reachable = true
    statusKnown = true
    errorKind = ""
    errorDetail = ""
  }

  function setFailure(kind, detail) {
    if (kind === "connection" || kind === "timeout") {
      reachable = false
      statusKnown = true
    } else if (kind === "http" || kind === "parse") {
      reachable = false
      statusKnown = true
    }
    errorKind = String(kind || "unknown")
    errorDetail = String(detail || "")
  }

  function clearMessages() {
    errorKind = ""
    errorDetail = ""
    notice = ""
  }

  // Apply one helper reply. `kind` says which list the reply carries.
  function applyReply(kind, payload) {
    if (!payload || payload.ok !== true) {
      setFailure(payload && payload.kind, payload && payload.error)
      return false
    }
    setConnected()
    if (kind === "status" && payload.version !== undefined && payload.version !== null) {
      version = String(payload.version)
    }
    if (payload.limit !== undefined && payload.limit !== null) wordLimit = Number(payload.limit)
    if (payload.items !== undefined && payload.items !== null) {
      if (kind === "rules") {
        rules = Model.ruleList(payload)
        rulesLoaded = true
      } else if (kind !== "status") {
        if (editing) _replyWhileEditing = true
        else words = Model.wordList(payload)
      }
    }
    notice = payload.warning !== undefined && payload.warning !== null ? String(payload.warning) : ""
    return true
  }

  // One reply from the helper: the JSON line it printed, or - when it printed
  // nothing at all - its own stderr, which is where a missing interpreter or a
  // mistyped helper path speaks.
  function applyProcessReply(kind, out, err) {
    var raw = String(out.text === undefined || out.text === null ? "" : out.text)
    var payload = Model.parseReply(raw)
    if (applyReply(kind, payload)) return
    var stderr = String(err.text === undefined || err.text === null ? "" : err.text).trim()
    if (raw.trim() === "" && stderr !== "") setFailure(payload.kind || "parse", stderr)
  }

  // -- writes ---------------------------------------------------------------
  // One write at a time, in the order asked for. Each write re-reads the list,
  // applies the change and then re-reads again inside the helper (read-back),
  // so what the panel shows afterwards is never the panel's own guess.

  function enqueue(kind, args) {
    _writeQueue = _writeQueue.concat([{ kind: kind, args: args }])
    pumpWrites()
  }

  function pumpWrites() {
    if (writeProcess.running || _writeQueue.length === 0) return
    var next = _writeQueue[0]
    _writeQueue = _writeQueue.slice(1)
    _writeKind = next.kind
    writeSeq += 1
    writeProcess.command = helperCommand(next.args)
    writeProcess.running = true
    writing = true
  }

  function addWord(text, weightText, aliasLine) {
    var weight = Model.parseWeight(weightText)
    if (!weight.ok) {
      setFailure("usage", weight.reason)
      return false
    }
    var args = ["words", "add", "--text", text]
    if (weight.value !== null) args = args.concat(["--weight", String(weight.value)])
    var aliases = Model.splitAliases(aliasLine)
    for (var i = 0; i < aliases.length; i++) args = args.concat(["--alias", aliases[i]])
    clearMessages()
    enqueue("words", args)
    return true
  }

  function updateWord(text, newText, weightText, aliasLine) {
    var weight = Model.parseWeight(weightText)
    if (!weight.ok) {
      setFailure("usage", weight.reason)
      return false
    }
    var args = ["words", "update", "--text", text]
    if (String(newText) !== String(text)) args = args.concat(["--new-text", newText])
    if (weight.value !== null) args = args.concat(["--weight", String(weight.value)])
    var aliases = Model.splitAliases(aliasLine)
    for (var i = 0; i < aliases.length; i++) args = args.concat(["--alias", aliases[i]])
    // Sending no alias and no clear flag would keep the old aliases, so an
    // emptied alias field means "no aliases" and says so explicitly.
    if (aliases.length === 0) args = args.concat(["--clear-aliases"])
    clearMessages()
    enqueue("words", args)
    return true
  }

  function deleteWord(text) {
    clearMessages()
    enqueue("words", ["words", "delete", "--text", text, "--confirm"])
    return true
  }

  Timer {
    id: refreshTimer
    // Polls only while the panel is open, so a closed panel costs nothing.
    interval: root.refreshIntervalSec * 1000
    repeat: true
    running: root.panelOpen && !root.editing && root.helperPath !== ""
    onTriggered: root.refreshWords()
  }

  Timer {
    id: settleTimer
    // After a write the Mac app may still be settling; one quiet re-read after
    // the round-trip shows whatever it did to the list.
    interval: 1200
    repeat: false
    onTriggered: root.refreshWords()
  }

  Process {
    id: statusProcess
    running: false
    command: []
    stdout: StdioCollector { id: statusOut; waitForEnd: true }
    stderr: StdioCollector { id: statusErr; waitForEnd: true }
    onExited: function(exitCode) {
      root.applyProcessReply("status", statusOut, statusErr)
    }
  }

  Process {
    id: wordsProcess
    running: false
    command: []
    stdout: StdioCollector { id: wordsOut; waitForEnd: true }
    stderr: StdioCollector { id: wordsErr; waitForEnd: true }
    onExited: function(exitCode) {
      root.refreshing = false
      root.applyProcessReply("words", wordsOut, wordsErr)
      if (root._refreshAfterWrite) {
        root._refreshAfterWrite = false
        root.refreshWords()
      }
    }
  }

  Process {
    id: rulesProcess
    running: false
    command: []
    stdout: StdioCollector { id: rulesOut; waitForEnd: true }
    stderr: StdioCollector { id: rulesErr; waitForEnd: true }
    onExited: function(exitCode) {
      root.applyProcessReply("rules", rulesOut, rulesErr)
    }
  }

  Process {
    id: writeProcess
    running: false
    command: []
    stdout: StdioCollector { id: writeOut; waitForEnd: true }
    stderr: StdioCollector { id: writeErr; waitForEnd: true }
    onExited: function(exitCode) {
      var kind = root._writeKind
      root.applyProcessReply(kind, writeOut, writeErr)
      root.writing = false
      root._writeKind = ""
      if (root._writeQueue.length === 0) settleTimer.restart()
      Qt.callLater(root.pumpWrites)
    }
  }
}