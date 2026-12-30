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
  readonly property bool correctionPrompt: boolSetting("correctionPrompt", true)
  readonly property string watcherPath: pluginDir === "" ? "" : pluginDir + "/bin/fvcorrect.py"
  readonly property string _testWatcher: Quickshell.env("FLUIDVOICE_TEST_WATCHER") || ""
  readonly property string _testEndpoint: Quickshell.env("FLUIDVOICE_TEST_ENDPOINT") || ""
  // The watcher reads this desktop's AT-SPI text events and Voxtype outcome.
  // Offscreen harness runs point at a fake API and must not start the real
  // watcher against the session's accessibility bus; a fake watcher path
  // overrides that for the prompt tests.
  readonly property bool watcherEnabled: correctionPrompt && pluginDir !== ""
    && (_testWatcher !== "" || _testEndpoint === "")

  // Corrected-word prompt state. pendingCorrection is { id, heard, corrected }
  // while a suggestion is waiting for the user; correctionChecked turns true
  // once the dictionary was read and the pair was not already covered.
  property var pendingCorrection: null
  property bool correctionChecked: false
  property bool correctionWriting: false
  property string _correctionCommand: ""
  property string _correctionId: ""
  readonly property bool watcherRunning: watcherProcess.running
  signal correctionReady()
  signal correctionFinished(string id, bool ok)

  // Transport state: what the last helper call observed about the way to
  // FluidVoice, kept apart from the transient message below so a local
  // validation error can neither dim nor un-dim the glyph.
  property string transport: ""
  property string transportDetail: ""
  readonly property bool reachable: transport === "connected" || transport === "http" || transport === "parse"
  readonly property bool statusKnown: transport !== ""
  property string version: ""
  property bool panelOpen: false

  // Dictionary state, always the read-back from FluidVoice.
  property var words: []
  property int wordLimit: Model.WORD_LIMIT
  property var rules: []
  // The replacements are an optional route the app may not serve, so their
  // outcome lives next to the words channel instead of inside it: a 404 here
  // must not colour the words list, the panel's error line or the bar.
  property bool rulesFailed: false
  property string rulesError: ""

  // Failure and progress reporting. errorKind is a stable token the panel
  // translates; errorDetail is the helper's own sentence, kept verbatim so a
  // bug report can quote what FluidVoice or the tunnel actually said. Local
  // validation reasons arrive as tokens too ("word.duplicate"), and the panel
  // translates those the same way.
  property string errorKind: ""
  property string errorDetail: ""
  property string notice: ""
  readonly property bool hasError: errorKind !== ""

  // A read is in flight from the moment it is asked for until its reply lands;
  // a write is in flight from the moment it is submitted until its reply has
  // been applied - its process can already report not running while onExited
  // still has to publish the message, and a queued write is in flight before it
  // starts. busy/writing must not report a settled queue before that message.
  readonly property bool refreshing: wordsProcess.running || _wordsRequested
  readonly property bool writing: writeProcess.running || _writeInFlight || _writeQueue.length > 0
  // True while an edit form is actually on screen (set by the panel). The
  // periodic re-read pauses then so the timer does not rebuild the rows under
  // the form; a manual refresh, a write's read-back and the settle re-read
  // after a write still run.
  property bool editing: false
  property var _writeQueue: []
  property bool _writeInFlight: false
  property string _writeKind: ""
  property string _writeCommand: ""
  property bool _refreshAfterWrite: false
  // Reads are marked as soon as they are asked for, not only once the process
  // object starts, so busy/refreshing answer truthfully in the same turn.
  property bool _wordsRequested: false
  property bool _rulesRequested: false
  // Which channel the visible message belongs to: a reply clears only what its
  // own channel put there, so a health probe cannot erase a failed word read.
  property string _messageOwner: ""

  signal writeFinished(string command, bool ok)

  readonly property bool polling: panelOpen && !editing

  readonly property bool busy: statusProcess.running || refreshing
    || rulesProcess.running || _rulesRequested || writing

  // One health probe at shell start, so the bar icon shows the real state
  // instead of guessing. The correction watcher runs beside it when enabled.
  Component.onCompleted: {
    if (helperPath !== "") refreshStatus()
    startWatcher()
  }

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

  function boolSetting(name, fallback) {
    var value = settings ? settings[name] : undefined
    if (value === undefined || value === null) return fallback
    if (typeof value === "boolean") return value
    var text = String(value).trim().toLowerCase()
    if (text === "true" || text === "1" || text === "yes") return true
    if (text === "false" || text === "0" || text === "no") return false
    return fallback
  }

  // The Host header names the port FluidVoice itself listens on, so a tunnel
  // forwarding a different local port still passes the app's allowlist.
  function helperCommand(args) {
    return [pythonBin, helperPath,
            "--endpoint=" + endpoint,
            "--host-header=" + "127.0.0.1:" + apiPort].concat(args)
  }

  function setOpen(open) {
    panelOpen = open
    if (open) refresh()
  }

  // -- corrected-word prompt -------------------------------------------------

  function startWatcher() {
    if (watcherProcess.running || !watcherEnabled || !helperPath) return
    watcherProcess.command = _testWatcher !== ""
      ? [pythonBin, _testWatcher]
      : [pythonBin, watcherPath]
    watcherProcess.running = true
  }

  function sendCorrectionDecision(id, outcome) {
    if (!watcherProcess.running || !id) return
    watcherProcess.write(JSON.stringify({ type: "decision", id: String(id), outcome: String(outcome) }) + "\n")
  }

  function handleWatcherLine(raw) {
    var payload = Model.parseReply(raw)
    if (!payload || payload.type !== "suggestion") return
    var id = String(payload.id === undefined || payload.id === null ? "" : payload.id).trim()
    var heard = String(payload.heard === undefined || payload.heard === null ? "" : payload.heard).trim()
    var corrected = String(payload.corrected === undefined || payload.corrected === null ? "" : payload.corrected).trim()
    if (id === "" || heard === "" || corrected === "") return
    if (heard.toLowerCase() === corrected.toLowerCase()) return
    if (pendingCorrection !== null) sendCorrectionDecision(pendingCorrection.id, "dismissed")
    pendingCorrection = { id: id, heard: heard, corrected: corrected }
    correctionChecked = false
    // Check the dictionary before showing: a pair that is already reachable
    // through an alias or replacement trigger is not asked about again.
    refreshWords()
    refreshRules()
    correctionRepliesChanged()
  }

  function correctionRepliesChanged() {
    if (pendingCorrection === null || correctionChecked) return
    if (_wordsRequested || _rulesRequested || wordsProcess.running || rulesProcess.running) return
    correctionChecked = true
    if (Model.correctionCovered(pendingCorrection, words, rules)) {
      var covered = pendingCorrection
      pendingCorrection = null
      sendCorrectionDecision(covered.id, "accepted")
      return
    }
    correctionReady()
  }

  function acceptCorrection() {
    if (pendingCorrection === null || !correctionChecked || correctionWriting) return false
    var suggestion = pendingCorrection
    var plan = Model.correctionPlan(suggestion, words, wordLimit)
    if (!plan.ok) {
      setMessage("usage", plan.reason)
      correctionFinished(suggestion.id, false)
      return false
    }
    clearMessages()
    var submitted = false
    if (plan.kind === "update") {
      _correctionCommand = "words update"
      submitted = updateWord(plan.word, plan.newText, Model.weightDraft(plan.weight), plan.aliasLine)
    } else {
      _correctionCommand = "words add"
      submitted = addWord(plan.text, "", plan.aliasLine)
    }
    if (!submitted) {
      _correctionCommand = ""
      correctionFinished(suggestion.id, false)
      return false
    }
    _correctionId = suggestion.id
    correctionWriting = true
    return true
  }

  function ignoreCorrection() {
    if (pendingCorrection === null || correctionWriting) return
    var id = pendingCorrection.id
    pendingCorrection = null
    sendCorrectionDecision(id, "ignored")
  }

  // Closing the panel leaves a pending prompt unanswered; record it as
  // dismissed so the watcher's cooldown applies instead of nagging next time.
  function dismissCorrection() {
    if (pendingCorrection === null || correctionWriting) return
    var id = pendingCorrection.id
    pendingCorrection = null
    sendCorrectionDecision(id, "dismissed")
  }

  function finishCorrectionWrite(command, ok) {
    if (!correctionWriting || command !== _correctionCommand) return
    var id = _correctionId
    _correctionCommand = ""
    _correctionId = ""
    correctionWriting = false
    if (ok) {
      if (pendingCorrection !== null && pendingCorrection.id === id) pendingCorrection = null
      sendCorrectionDecision(id, "accepted")
    }
    correctionFinished(id, ok)
  }

  function refresh() {
    if (helperPath === "") {
      setFailure("usage", "bin/fvctl.py cannot be run: the plugin directory is unknown")
      return
    }
    clearMessages()
    refreshStatus()
    refreshWords()
  }

  function refreshStatus() {
    if (statusProcess.running) return
    statusProcess.command = helperCommand(["status"])
    statusProcess.running = true
  }

  function refreshWords() {
    if (wordsProcess.running || _wordsRequested) {
      _refreshAfterWrite = true
      return
    }
    _wordsRequested = true
    wordsProcess.command = helperCommand(["words", "list"])
    wordsProcess.running = true
  }

  function refreshRules() {
    if (rulesProcess.running || _rulesRequested) return
    _rulesRequested = true
    rulesProcess.command = helperCommand(["rules", "list"])
    rulesProcess.running = true
  }

  // What a failure kind says about the way to FluidVoice: "" when it says
  // nothing about it (a write result or a local validation), otherwise the
  // state the bar and the panel show.
  function transportFor(kind) {
    if (kind === "connection" || kind === "timeout") return kind
    if (kind === "http") return "http"
    if (kind === "parse") return "parse"
    if (kind === "helper") return "helper"
    if (kind === "usage" || kind === "deny") return "local"
    return ""
  }

  // Failures that are about the way to FluidVoice itself rather than about one
  // route: a successful status, words or write reply heals them, so a recovered
  // tunnel does not leave a stale "connection refused" on screen. A rules reply
  // deliberately does not touch the transport, so an optional read cannot colour
  // it.
  function transportWide(kind) {
    return kind === "connection" || kind === "timeout" || kind === "helper"
  }

  // A successful reply: the transport answered, and a transport-wide failure
  // heals with it, whoever reported it. A route's own failure or a write report
  // stays with the channel that set it.
  function setConnected(owner, warning) {
    transport = "connected"
    transportDetail = ""
    if (_messageOwner !== "" && _messageOwner !== owner && !transportWide(errorKind)) return
    var text = warning !== undefined && warning !== null ? String(warning) : ""
    _messageOwner = text !== "" ? String(owner) : ""
    errorKind = ""
    errorDetail = ""
    notice = text
  }

  // The transient message of a validation, with no statement about the
  // transport. Any successful reply may clear it.
  function setMessage(kind, detail) {
    _messageOwner = ""
    notice = ""
    errorKind = String(kind || "unknown")
    errorDetail = String(detail || "")
  }

  // A failure of the call itself: it also says something about the way to
  // FluidVoice when the kind is a transport or configuration one, and it
  // belongs to the channel that made the call.
  function setFailure(kind, detail, owner, cause) {
    var name = String(kind || "unknown")
    var state = transportFor(cause || name)
    if (state !== "") {
      transport = state
      transportDetail = String(detail || "")
    }
    if (owner !== "write" && _messageOwner === "write"
        && (errorKind === "conflict" || errorKind === "readback")) return
    _messageOwner = String(owner || "")
    notice = ""
    errorKind = name
    errorDetail = String(detail || "")
  }

  function clearMessages() {
    _messageOwner = ""
    errorKind = ""
    errorDetail = ""
    notice = ""
  }

  function applyWords(payload) {
    if (payload.limit !== undefined && payload.limit !== null) wordLimit = Number(payload.limit)
    if (payload.items !== undefined && payload.items !== null) words = Model.wordList(payload)
  }

  // Apply one helper reply. `kind` says which list the reply carries, `owner`
  // which channel made the call.
  function applyReply(kind, payload, owner) {
    if (!payload || payload.ok !== true) {
      if (kind === "rules") {
        rulesFailed = true
        rulesError = String(payload && payload.error !== undefined && payload.error !== null ? payload.error : "")
        return false
      }
      if (owner === "write" && payload && payload.kind === "conflict") {
        setConnected(owner)
        applyWords(payload)
      }
      setFailure(payload && payload.kind, payload && payload.error, owner, payload && payload.cause)
      return false
    }
    if (kind === "rules") {
      rulesFailed = false
      rulesError = ""
      rules = Model.ruleList(payload)
      return true
    }
    setConnected(owner, payload.warning !== undefined && payload.warning !== null ? String(payload.warning) : "")
    if (kind === "status" && payload.version !== undefined && payload.version !== null) {
      version = String(payload.version)
    }
    applyWords(payload)
    if (owner === "write" && payload.conflict === true) {
      setFailure("conflict", payload.warning, owner)
      return false
    }
    return true
  }

  // One reply from the helper. When no readable JSON line came back, the helper
  // itself failed - a missing script, a traceback, a crash - and that is a local
  // failure, not FluidVoice answering badly and not the Mac being gone.
  function applyProcessReply(kind, out, err, owner) {
    var raw = String(out.text === undefined || out.text === null ? "" : out.text)
    var payload = Model.parseReply(raw)
    if (payload.parsed === false) {
      var stderr = String(err.text === undefined || err.text === null ? "" : err.text).trim()
      var detail = stderr !== "" ? stderr : payload.error
      if (kind === "rules") {
        rulesFailed = true
        rulesError = String(detail)
        return false
      }
      setFailure("helper", detail, owner)
      return false
    }
    return applyReply(kind, payload, owner)
  }

  // Quickshell reports a process it could not execute through runningChanged()
  // without ever emitting started(), so that is where a helper that cannot be
  // run is reported instead of leaving the panel waiting for a reply.
  function processDidNotStart(kind) {
    var detail = "could not run " + pythonBin + " - check the python setting"
    if (kind === "rules") {
      _rulesRequested = false
      rulesFailed = true
      rulesError = detail
      correctionRepliesChanged()
      return
    }
    if (kind === "words") _wordsRequested = false
    setFailure("helper", detail, kind)
    if (kind === "words") correctionRepliesChanged()
    if (kind !== "write") return
    var command = _writeCommand
    _writeKind = ""
    writeFinished(command, false)
    finishCorrectionWrite(command, false)
    // A write the helper never started is in flight until its failure has been
    // published too, exactly like one that exited.
    _writeInFlight = false
    Qt.callLater(pumpWrites)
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
    // A previous write's delayed read must not race the next write's result.
    settleTimer.stop()
    var next = _writeQueue[0]
    _writeQueue = _writeQueue.slice(1)
    _writeKind = next.kind
    _writeCommand = next.args.length >= 2 ? String(next.args[0]) + " " + String(next.args[1]) : ""
    _writeInFlight = true
    writeProcess.command = helperCommand(next.args)
    writeProcess.running = true
  }

  function addWord(text, weightText, aliasLine) {
    var weight = Model.parseWeight(weightText)
    if (!weight.ok) {
      setMessage("usage", weight.reason)
      return false
    }
    var args = ["words", "add", "--text=" + String(text)]
    if (weight.value !== null) args = args.concat(["--weight=" + String(weight.value)])
    var aliases = Model.splitAliases(aliasLine)
    for (var i = 0; i < aliases.length; i++) args = args.concat(["--alias=" + aliases[i]])
    clearMessages()
    enqueue("words", args)
    return true
  }

  function updateWord(text, newText, weightText, aliasLine) {
    var weight = Model.parseWeight(weightText)
    if (!weight.ok) {
      setMessage("usage", weight.reason)
      return false
    }
    var args = ["words", "update", "--text=" + String(text)]
    if (String(newText) !== String(text)) args = args.concat(["--new-text=" + String(newText)])
    if (weight.value !== null) args = args.concat(["--weight=" + String(weight.value)])
    var aliases = Model.splitAliases(aliasLine)
    for (var i = 0; i < aliases.length; i++) args = args.concat(["--alias=" + aliases[i]])
    // Sending no alias and no clear flag would keep the old aliases, so an
    // emptied alias field means "no aliases" and says so explicitly.
    if (aliases.length === 0) args = args.concat(["--clear-aliases"])
    clearMessages()
    enqueue("words", args)
    return true
  }

  function deleteWord(text) {
    clearMessages()
    enqueue("words", ["words", "delete", "--text=" + String(text), "--confirm"])
    return true
  }

  Timer {
    id: refreshTimer
    // Polls only while the panel is open and nothing is being edited, so a
    // closed panel costs nothing and an open editor is not rebuilt underneath.
    interval: root.refreshIntervalSec * 1000
    repeat: true
    running: root.polling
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
    property bool startedRun: false
    stdout: StdioCollector { id: statusOut; waitForEnd: true }
    stderr: StdioCollector { id: statusErr; waitForEnd: true }
    onStarted: startedRun = true
    onRunningChanged: {
      if (running) return
      if (startedRun) { startedRun = false; return }
      root.processDidNotStart("status")
    }
    onExited: function(exitCode) {
      root.applyProcessReply("status", statusOut, statusErr, "status")
    }
  }

  Process {
    id: wordsProcess
    running: false
    command: []
    property bool startedRun: false
    stdout: StdioCollector { id: wordsOut; waitForEnd: true }
    stderr: StdioCollector { id: wordsErr; waitForEnd: true }
    onStarted: startedRun = true
    onRunningChanged: {
      if (running) return
      if (startedRun) { startedRun = false; return }
      root.processDidNotStart("words")
    }
    onExited: function(exitCode) {
      root._wordsRequested = false
      root.applyProcessReply("words", wordsOut, wordsErr, "words")
      if (root._refreshAfterWrite) {
        root._refreshAfterWrite = false
        root.refreshWords()
      }
      root.correctionRepliesChanged()
    }
  }

  Process {
    id: rulesProcess
    running: false
    command: []
    property bool startedRun: false
    stdout: StdioCollector { id: rulesOut; waitForEnd: true }
    stderr: StdioCollector { id: rulesErr; waitForEnd: true }
    onStarted: startedRun = true
    onRunningChanged: {
      if (running) return
      if (startedRun) { startedRun = false; return }
      root.processDidNotStart("rules")
    }
    onExited: function(exitCode) {
      root._rulesRequested = false
      root.applyProcessReply("rules", rulesOut, rulesErr, "rules")
      root.correctionRepliesChanged()
    }
  }

  Process {
    id: watcherProcess
    running: false
    command: []
    stdinEnabled: true
    stdout: SplitParser {
      onRead: function(data) { root.handleWatcherLine(data) }
    }
    onRunningChanged: {
      if (running) return
      // Without a watcher no decision can be delivered; do not leave a prompt
      // up whose Accept or Ignore would go nowhere.
      if (!root.correctionWriting && root.pendingCorrection !== null) root.pendingCorrection = null
    }
  }

  Process {
    id: writeProcess
    running: false
    command: []
    property bool startedRun: false
    stdout: StdioCollector { id: writeOut; waitForEnd: true }
    stderr: StdioCollector { id: writeErr; waitForEnd: true }
    onStarted: startedRun = true
    onRunningChanged: {
      if (running) return
      if (startedRun) { startedRun = false; return }
      root.processDidNotStart("write")
    }
    onExited: function(exitCode) {
      var kind = root._writeKind
      var ok = root.applyProcessReply(kind, writeOut, writeErr, "write")
      root._writeKind = ""
      if (ok && root._writeQueue.length === 0) settleTimer.restart()
      root.writeFinished(root._writeCommand, ok)
      root.finishCorrectionWrite(root._writeCommand, ok)
      // Only now is the reply's message in place, so only now may the queue read
      // as settled.
      root._writeInFlight = false
      Qt.callLater(root.pumpWrites)
    }
  }
}