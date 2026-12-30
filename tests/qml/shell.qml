import Quickshell
import QtQuick
import qs.Commons as Commons

// Drives the real BarWidget.qml, FluidVoicePanel.qml and Service.qml offscreen against
// tools/fake-fluidvoice.py, which tests/qml_logic.py starts and points at with
// FLUIDVOICE_TEST_ENDPOINT. It checks the parts that fail silently: the glyph,
// the read-back after a write, the delete confirmation (twice, through the
// dialog the panel shows), the Replacements tab, and that an open edit form
// keeps what was typed and the focus while the read-backs of a delete, an add
// and a manual refresh still land.
//
// Each step waits for the helper process the step before it started to finish
// and for its read-back to show up, instead of advancing on a fixed tick: a
// loaded machine must not turn a correct plugin into a failed check. The 45 s
// kill timer in tests/qml_logic.py is the bound.
//
// Run through tests/qml_logic.py, which builds the module links this needs.
ShellRoot {
  Item {
    id: harness
    width: 420
    height: 60

    property int failures: 0
    property int step: 0
    property var rowsBefore: null
    property var rulesBefore: null
    property string wordsBefore: ""
    property string draftBefore: ""
    property string aliasDraft: ""
    property string endpoint: Quickshell.env("FLUIDVOICE_TEST_ENDPOINT") || ""
    property string noRulesEndpoint: Quickshell.env("FLUIDVOICE_TEST_ENDPOINT_NO_RULES") || ""
    property string noWordsEndpoint: Quickshell.env("FLUIDVOICE_TEST_ENDPOINT_NO_WORDS") || ""
    property string conflictEndpoint: Quickshell.env("FLUIDVOICE_TEST_ENDPOINT_CONFLICT") || ""
    property string unconfirmedEndpoint: Quickshell.env("FLUIDVOICE_TEST_ENDPOINT_UNCONFIRMED") || ""

    function check(name, got, want) {
      if (String(got) === String(want)) {
        console.log("  ok   " + name)
      } else {
        failures++
        console.log("  FAIL " + name + ": got " + JSON.stringify(got)
                    + ", wanted " + JSON.stringify(want))
      }
    }

    function checkTrue(name, got) { check(name, got === true, true) }

    // The same catalog the bar uses, so a tooltip check compares against the
    // catalogue instead of against the sentence the implementation built.
    Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

    // The bar host's surface, as the real Bar.qml offers it to a widget.
    QtObject {
      id: fakeBar
      property color foreground: "#eeeeee"
      property color barForeground: "#eeeeee"
      property color background: "#111111"
      property color urgent: "#ff5566"
      property bool vertical: false
      property int barSize: 28
      property string fontFamily: "monospace"
      property string position: "top"
      property bool activePopout: false
      property bool foregroundAnimationEnabled: false
      function run(command) {}
      function moduleWidgets(id) { return [widget] }
      function showTooltip(target, text) {}
      function hideTooltip(target) {}
      function registerClickTarget(target) {}
      function unregisterClickTarget(target) {}
      function switchPanelFrom(owner, direction) { return false }
    }

    BarWidget {
      id: widget
      bar: fakeBar
      // The fake has to be the origin from the moment of creation. The Service
      // probes its configured endpoint in Component.onCompleted - before any
      // test step runs - and with empty settings that endpoint falls back to
      // the plugin's real default port, so on a machine where FluidVoice really
      // listens there the start-up probe would reach the real service. Point the
      // settings at the fake here; the placeholder keeps even a misconfigured
      // run (no FLUIDVOICE_TEST_ENDPOINT) off the real port.
      settings: ({
        baseUrl: harness.endpoint === "" ? "http://127.0.0.1:1" : harness.endpoint,
        apiPort: 47733
      })
    }

    // The bar's own lookup: the icon button is the child that carries a tooltip.
    function iconButton() {
      for (var i = 0; i < widget.children.length; i++) {
        if ("tooltipText" in widget.children[i]) return widget.children[i]
      }
      return null
    }

    function words() { return widget.service ? widget.service.words : [] }
    function wordsText() {
      var list = words()
      var texts = []
      for (var i = 0; i < list.length; i++) texts.push(String(list[i].text))
      return texts.join(",")
    }
    function wordByText(text) {
      var list = words()
      for (var i = 0; i < list.length; i++) if (String(list[i].text) === text) return list[i]
      return null
    }

    function findChild(item, predicate) {
      if (item === null || item === undefined) return null
      var list = item.children || []
      for (var i = 0; i < list.length; i++) {
        if (predicate(list[i])) return list[i]
        var found = findChild(list[i], predicate)
        if (found !== null) return found
      }
      return null
    }

    // Whether every item above this one is shown, so the field found is the one
    // in the open edit form and not a hidden row's copy of the same state.
    function shown(item) {
      var node = item
      while (node !== null && node !== undefined) {
        if (node.visible === false) {
          console.log("  hidden by " + (node.objectName !== "" ? node.objectName : "an unnamed item"))
          return false
        }
        node = node.parent
      }
      return true
    }

    // The edit field of the form that is on screen.
    function editFieldFor(text) {
      return findChild(widget.panel ? widget.panel.loadedContent : null, function(item) {
        return item.text !== undefined && item.placeholderText !== undefined
          && String(item.text).indexOf(text) === 0 && harness.shown(item)
      })
    }

    // The visible text field carrying this placeholder, e.g. the edit form's
    // weight field (the add form's own fields come later in the panel).
    function formField(placeholder) {
      return findChild(widget.panel ? widget.panel.loadedContent : null, function(item) {
        return item.placeholderText === placeholder && harness.shown(item)
      })
    }

    // The search box: the first text field of the panel, above the word rows.
    function searchField() {
      return findChild(widget.panel ? widget.panel.loadedContent : null, function(item) {
        return item.text !== undefined && item.placeholderText !== undefined
      })
    }

    // An item the panel marks with an objectName, e.g. the Replacements hint.
    function namedItem(name) {
      return findChild(widget.panel ? widget.panel.loadedContent : null, function(item) {
        return item.objectName === name
      })
    }

    // The confirmation dialog the panel opens before writing a delete.
    function deleteDialog() {
      return findChild(widget.panel ? widget.panel.loadedContent : null, function(item) {
        return item.opened !== undefined && item.confirmText !== undefined
          && item.cancelText !== undefined
      })
    }

    // The add form's three fields: the text fields a user meets last, after the
    // search box and the row editors.
    function collectFields(item, found) {
      if (item === null || item === undefined) return
      var list = item.children || []
      for (var i = 0; i < list.length; i++) {
        var child = list[i]
        if (child.text !== undefined && child.placeholderText !== undefined) found.push(child)
        harness.collectFields(child, found)
      }
    }

    function addForm() {
      var found = []
      harness.collectFields(widget.panel ? widget.panel.loadedContent : null, found)
      return found.length >= 3 ? found.slice(found.length - 3) : []
    }

    // True once no helper process is outstanding, so a step can look at the
    // read-back instead of at a timer.
    function settled() {
      return widget.service !== null && widget.service.busy === false
    }

    function tally() {
      if (failures === 0) console.log("  ALL OK")
      else console.log("  " + failures + " FAILED")
      finished = true
    }
    property bool finished: false

    // Every write reply the service publishes. At that instant the reply's own
    // message must already be in place and the queue must not already read as
    // settled: a settled queue that has not published why a write failed is how
    // a rejection disappears from the panel.
    property int writeReplies: 0
    property int repliesWhileIdle: 0

    Connections {
      target: widget.service
      function onWriteFinished(command, ok) {
        harness.writeReplies++
        if (widget.service.writing !== true) harness.repliesWhileIdle++
        if (ok !== true && widget.service.hasError !== true) harness.repliesWhileIdle++
      }
    }

    Timer {
      interval: 60
      repeat: true
      running: !harness.finished
      onTriggered: harness.advance()
    }

    function advance() {
      if (widget.service === null) return

      if (step === 0) {
        var button = iconButton()
        checkTrue("the bar icon exists", button !== null)
        checkTrue("the icon is drawn from our own glyph component", button !== null && button.iconComponent !== null)
        checkTrue("the icon has a tooltip", button !== null && String(button.tooltipText).indexOf("FluidVoice") >= 0)
        checkTrue("the widget is sized by its icon", widget.implicitWidth > 0 && widget.implicitHeight > 0)
        checkTrue("the panel component loaded", widget.service !== null)
        checkTrue("the endpoint is configured for the test", harness.endpoint !== "")
        // The real settings path: the panel gets its endpoint from shell.json.
        widget.settings = ({ baseUrl: harness.endpoint, apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.refresh()
        step = 1
        return
      }

      if (step === 1) {
        // setOpen() is what the panel calls when it opens; it refreshes too.
        // The widget was created pointed at the fake - its settings binding
        // carries the test endpoint - so the shell-start health probe already
        // asks the fake. Wait for the probes and the words read to settle, then
        // read the state they produced; the version must be the fake's.
        if (widget.service.busy) return
        if (widget.service.reachable !== true || words().length !== 3) {
          widget.refresh()
          return
        }
        var loaded = widget.service
        checkTrue("the service reached FluidVoice", loaded.reachable === true)
        checkTrue("the bar icon reads as connected", widget.connected === true && widget.unreachable === false)
        check("the API version is the one the helper tested against", loaded.version, "1.6.13")
        check("the word list came from the fake API", harness.wordsText(), "Ansible,Kubergruen,Zahnradpumpe")
        check("the limit comes from the read-back", loaded.wordLimit, 256)
        step = 2
        return
      }

      if (step === 2) {
        if (!harness.settled()) return
        checkTrue("a word can be added", widget.service.addWord("Ritzelwelle", "1.4", "Ritzel welle"))
        step = 3
        return
      }

      if (step === 3) {
        if (!harness.settled() || words().length !== 4) return
        check("the read-back shows the new word", harness.wordsText(), "Ansible,Kubergruen,Zahnradpumpe,Ritzelwelle")
        var added = harness.wordByText("Ritzelwelle")
        check("the weight arrived", added ? String(added.weight) : "missing", "1.4")
        check("aliases are the normalized read-back", added ? String(added.aliases) : "missing", "ritzel welle")
        step = 4
        return
      }

      if (step === 4) {
        // Editing goes through the panel, which validates before writing.
        if (!harness.settled()) return
        var panel = widget.panel
        panel.beginEdit(harness.wordByText("Kubergruen"))
        panel.draftWord = "Kubergruen klein"
        panel.draftWeight = "1.9"
        panel.draftAliases = ""
        checkTrue("the panel accepts the edit", panel.saveEdit())
        step = 5
        return
      }

      if (step === 5) {
        if (!harness.settled() || harness.wordByText("Kubergruen klein") === null) return
        check("the rename replaced the word in place", harness.wordsText(), "Ansible,Kubergruen klein,Zahnradpumpe,Ritzelwelle")
        var renamed = harness.wordByText("Kubergruen klein")
        check("the edited weight arrived", renamed ? String(renamed.weight) : "missing", "1.9")
        check("the old text is gone", harness.wordByText("Kubergruen"), null)
        step = 6
        return
      }

      if (step === 6) {
        if (!harness.settled()) return
        widget.panel.show()
        step = 7
        return
      }

      if (step === 7) {
        // Deleting always asks first, and only the dialog's confirmation writes.
        var dialog = harness.deleteDialog()
        if (!harness.settled() || dialog === null) return
        check("the local validation rejects a duplicate", widget.panel.addWord("Zahnradpumpe", "", "") === false, true)
        // The confirmation neutralises what FluidVoice stores before showing it.
        widget.panel.askDelete("Kuber<gruen>\nZahnrad")
        checkTrue("the confirmation drops markup", String(dialog.message).indexOf("<") < 0 && String(dialog.message).indexOf(">") < 0)
        checkTrue("the neutralised word is still named", String(dialog.message).indexOf("Kubergruen Zahnrad") >= 0)
        widget.panel.deleteTarget = ""
        checkTrue("cancelling closes the dialog", dialog.opened === false)
        widget.panel.askDelete("Ansible")
        check("delete asks before writing", widget.panel.deleteTarget, "Ansible")
        checkTrue("the confirmation is shown", dialog.opened === true)
        check("the confirmation names the word", String(dialog.message).indexOf("Ansible") >= 0, true)
        check("nothing was deleted yet", harness.wordByText("Ansible") !== null, true)
        dialog.confirmed()
        check("confirming closes the dialog", widget.panel.deleteTarget, "")
        checkTrue("the dialog is closed again", dialog.opened === false)
        step = 8
        return
      }

      if (step === 8) {
        if (!harness.settled() || harness.wordByText("Ansible") !== null) return
        check("the word is gone after the read-back", harness.wordsText(), "Kubergruen klein,Zahnradpumpe,Ritzelwelle")
        widget.panel.tab = "rules"
        step = 9
        return
      }

      if (step === 9) {
        var service = widget.service
        if (!harness.settled() || service.rules.length !== 2) return
        check("both replacements arrived", service.rules.length, 2)
        check("a replacement keeps its id", String(service.rules[0].id || "").length > 0, true)
        // Every switch back to the tab re-reads the list, not only the first.
        widget.panel.tab = "words"
        widget.panel.tab = "rules"
        checkTrue("switching to Replacements re-reads them", service.busy === true)
        step = 10
        return
      }

      if (step === 10) {
        // A route FluidVoice does not serve must stay on the Replacements tab.
        // Only that one read is in flight, so the outcome cannot depend on which
        // other reply lands first.
        if (!harness.settled()) return
        harness.wordsBefore = harness.wordsText()
        widget.settings = ({ baseUrl: harness.noRulesEndpoint, apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        harness.searchField().text = "xyz"
        widget.service.refreshRules()
        step = 11
        return
      }

      if (step === 11) {
        if (!harness.settled() || widget.service.rulesFailed !== true) return
        var hint = harness.namedItem("rulesFailedHint")
        var empty = harness.namedItem("rulesEmptyState")
        var failedPrefix = strings.t("rules.failed", "").split("%1")[0].trim()
        checkTrue("the Replacements tab says the list could not be read", hint !== null && hint.visible === true)
        checkTrue("the hint is the catalogue sentence", failedPrefix !== "" && hint !== null && String(hint.text).indexOf(failedPrefix) >= 0)
        checkTrue("the hint names the reason", hint !== null && String(hint.text).length > failedPrefix.length)
        checkTrue("the tab does not claim the list is empty", empty !== null && empty.visible === false)
        check("the refused optional read leaves the transport alone", widget.service.transport, "connected")
        checkTrue("it leaves the panel error line empty", widget.service.hasError === false)
        check("it leaves the words list untouched", harness.wordsText(), harness.wordsBefore)
        check("it leaves the replacements list in place", widget.service.rules.length, 2)
        // A rules read that works again must not claim to have repaired the words.
        widget.settings = ({ baseUrl: harness.endpoint, apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshRules()
        step = 12
        return
      }

      if (step === 12) {
        if (!harness.settled() || widget.service.rulesFailed !== false) return
        harness.searchField().text = ""
        check("the served route fills the list again", widget.service.rules.length, 2)
        harness.rulesBefore = widget.service.rules
        widget.panel.refresh()
        step = 13
        return
      }

      if (step === 13) {
        if (!harness.settled()) return
        checkTrue("a manual refresh re-reads the visible Replacements", widget.service.rules !== harness.rulesBefore)
        var panel = widget.panel
        panel.tab = "words"
        panel.beginEdit(harness.wordByText("Zahnradpumpe"))
        step = 14
        return
      }

      if (step === 14) {
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the edit field shows the read-back word", field !== null ? String(field.text) : "missing", "Zahnradpumpe")
        checkTrue("the edit field takes the input focus", field !== null && field.focus === true)
        if (field !== null) field.text = "Zahnradpumpe zwei"
        check("typing reaches the panel's edit state", widget.panel.draftWord, "Zahnradpumpe zwei")
        checkTrue("the periodic re-read pauses while the form is on screen", widget.service.polling === false)
        step = 15
        return
      }

      if (step === 15) {
        // The gates follow the form that is on screen, not a parked draft.
        widget.panel.tab = "rules"
        checkTrue("leaving the Words tab releases the edit gates", widget.service.polling === true)
        checkTrue("the key catcher works again off the Words tab", widget.panel.loadedContent.blocked === false)
        widget.panel.tab = "words"
        var search = harness.searchField()
        search.text = "Ritzel"
        checkTrue("filtering the edited row out releases the edit gates", widget.service.polling === true)
        search.text = ""
        step = 16
        return
      }

      if (step === 16) {
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the form comes back with the typed word", field !== null ? String(field.text) : "missing", "Zahnradpumpe zwei")
        checkTrue("the form comes back focused", field !== null && field.focus === true)
        checkTrue("the periodic re-read stays paused once the form is back", widget.service.polling === false)
        checkTrue("the key catcher steps aside for the form again", widget.panel.loadedContent.blocked === true)
        step = 17
        return
      }

      if (step === 17) {
        // A user write while the form is open: the read-back must still land.
        var dialog = harness.deleteDialog()
        widget.panel.askDelete("Ritzelwelle")
        check("delete asks before writing with a form open", widget.panel.deleteTarget, "Ritzelwelle")
        checkTrue("the confirmation is shown the second time", dialog !== null && dialog.opened === true)
        dialog.confirmed()
        check("confirming closes the dialog again", widget.panel.deleteTarget, "")
        step = 18
        return
      }

      if (step === 18) {
        if (!harness.settled() || harness.wordByText("Ritzelwelle") !== null) return
        check("the deleted word is gone from the list the panel shows", harness.wordsText(), "Kubergruen klein,Zahnradpumpe")
        check("the form stayed open", widget.panel.editingText, "Zahnradpumpe")
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the typed word survives the delete's read-back", widget.panel.draftWord, "Zahnradpumpe zwei")
        check("the re-created field shows the typed word", field !== null ? String(field.text) : "missing", "Zahnradpumpe zwei")
        checkTrue("the re-created field takes the input focus", field !== null && field.focus === true)
        step = 19
        return
      }

      if (step === 19) {
        checkTrue("a word can be added while the form is open", widget.panel.addWord("Neuewelle", "", ""))
        step = 20
        return
      }

      if (step === 20) {
        if (!harness.settled() || harness.wordByText("Neuewelle") === null) return
        check("the added word is in the list the panel shows", harness.wordsText(), "Kubergruen klein,Zahnradpumpe,Neuewelle")
        check("the form stayed open after the add", widget.panel.editingText, "Zahnradpumpe")
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the re-created field still shows the typed word", field !== null ? String(field.text) : "missing", "Zahnradpumpe zwei")
        checkTrue("the re-created field keeps the input focus", field !== null && field.focus === true)
        harness.rowsBefore = widget.panel.filteredWords
        widget.panel.refresh()
        checkTrue("a manual refresh reads the list while the form is open", widget.service.refreshing === true)
        step = 21
        return
      }

      if (step === 21) {
        if (!harness.settled()) return
        checkTrue("the manual refresh takes effect while the form is open", widget.panel.filteredWords !== harness.rowsBefore)
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the field still shows the typed word after the refresh", field !== null ? String(field.text) : "missing", "Zahnradpumpe zwei")
        checkTrue("the field still takes the input focus after the refresh", field !== null && field.focus === true)
        checkTrue("the form saves what it shows", widget.panel.saveEdit())
        step = 22
        return
      }

      if (step === 22) {
        if (!harness.settled() || harness.wordByText("Zahnradpumpe zwei") === null) return
        check("the saved rename is the one the form showed", harness.wordsText(), "Kubergruen klein,Zahnradpumpe zwei,Neuewelle")
        checkTrue("the periodic re-read resumes once the edit is closed", widget.service.polling === true)
        step = 23
        return
      }

      if (step === 23) {
        // The bar host's own entry point, and the search box owns its text.
        var search = harness.searchField()
        search.text = "Kubergruen"
        check("typing in the search box filters the list", widget.panel.filteredWords.length, 1)
        widget.panel.hide()
        checkTrue("the panel closes", widget.opened === false)
        widget.open()
        checkTrue("the bar host opens the panel through open()", widget.opened === true)
        check("reopening clears the search box", search.text, "")
        check("reopening shows the unfiltered list", widget.panel.filteredWords.length, 3)
        step = 24
        return
      }

      if (step === 24) {
        if (!harness.settled()) return
        checkTrue("the panel is error-free before the endpoint changes", widget.service.hasError === false)
        // A closed port must be reported as a connection failure, not hidden
        // behind a parse error and not retried.
        widget.settings = ({ baseUrl: "http://127.0.0.1:1", apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshStatus()
        step = 25
        return
      }

      if (step === 25) {
        if (!harness.settled() || widget.service.hasError !== true) return
        checkTrue("an unreachable endpoint is reported", widget.service.hasError === true)
        check("the failure is a connection failure", widget.service.errorKind, "connection")
        checkTrue("the service does not claim the Mac is reachable", widget.service.reachable === false)
        checkTrue("the failure names the endpoint that refused", String(widget.service.errorDetail).length > 0)
        step = 26
        return
      }

      if (step === 26) {
        if (!harness.settled()) return
        check("the same failure is still shown, not retried away", widget.service.errorKind, "connection")
        checkTrue("nothing is being retried in the background", widget.service.busy === false)
        checkTrue("the bar icon reads the failure as unreachable", widget.unreachable === true)
        checkTrue("an unreachable Mac dims the glyph", String(widget.iconColor) !== String(widget.barForeground))
        // A local validation error is not a transport answer.
        check("the local validation rejects a duplicate", widget.panel.addWord("Neuewelle", "", "") === false, true)
        check("a local error leaves the transport state alone", widget.service.transport, "connection")
        checkTrue("a local error keeps the glyph dimmed", widget.unreachable === true && String(widget.iconColor) !== String(widget.barForeground))
        checkTrue("no local token reaches the tooltip", widget.tooltip.indexOf("word.duplicate") < 0)
        // Put the status channel back in charge of the message, so the recovery
        // below has to clear a transport error it did not raise itself.
        widget.service.refreshStatus()
        step = 27
        return
      }

      if (step === 27) {
        if (!harness.settled() || widget.service.errorKind !== "connection") return
        // The way back: one successful words read, no second status probe.
        widget.settings = ({ baseUrl: harness.endpoint, apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshWords()
        step = 28
        return
      }

      if (step === 28) {
        if (!harness.settled()) return
        checkTrue("a successful read ends the unreachable state", widget.connected === true)
        checkTrue("the recovered Mac is not dimmed", String(widget.iconColor) === String(widget.barForeground))
        checkTrue("no stale transport error is left after recovery", widget.service.hasError === false)
        check("the connected tooltip names the version", widget.tooltip.indexOf("1.6.13") >= 0, true)
        // A wrong Host port makes FluidVoice answer 403: an answer, not silence.
        widget.settings = ({ baseUrl: harness.endpoint, apiPort: 47734 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshStatus()
        step = 29
        return
      }

      if (step === 29) {
        if (!harness.settled() || widget.service.hasError !== true) return
        check("a refused request is an HTTP failure", widget.service.errorKind, "http")
        check("the refusal is the transport state", widget.service.transport, "http")
        checkTrue("a Mac that answered counts as reachable", widget.service.reachable === true)
        checkTrue("the bar icon does not read that as unreachable", widget.unreachable === false)
        checkTrue("the bar icon reads the refusal as a configuration problem", widget.refused === true)
        checkTrue("a refusal does not dim the glyph", String(widget.iconColor) === String(widget.barForeground))
        var refusedText = strings.t("bar.refused", "")
        var portText = strings.t("bar.checkPort", "")
        var unreachableText = strings.t("bar.unreachable", "")
        checkTrue("the refusal tooltip says the request was refused", refusedText !== "" && widget.tooltip.indexOf(refusedText) >= 0)
        checkTrue("the refusal tooltip names the fix", portText !== "" && widget.tooltip.indexOf(portText) >= 0)
        checkTrue("the refusal tooltip never says unreachable", unreachableText !== "" && widget.tooltip.indexOf(unreachableText) < 0)
        widget.settings = ({ baseUrl: harness.endpoint, apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshStatus()
        step = 30
        return
      }

      if (step === 30) {
        if (!harness.settled() || widget.service.hasError !== false) return
        checkTrue("the right port reads as connected again", widget.connected === true)
        // A write the helper rejects must keep its message on screen.
        widget.panel.beginEdit({ text: "GibtEsNicht", weight: 1, aliases: [] })
        checkTrue("the panel accepts the edit", widget.panel.saveEdit())
        step = 31
        return
      }

      if (step === 31) {
        if (!harness.settled() || widget.service.hasError !== true) return
        check("the rejected write says why", widget.service.errorKind, "notfound")
        checkTrue("the rejected write names the word", String(widget.service.errorDetail).indexOf("GibtEsNicht") >= 0)
        check("a write result is not a transport state", widget.service.transport, "connected")
        // A plain read must not erase it.
        widget.service.refreshWords()
        step = 32
        return
      }

      if (step === 32) {
        if (!harness.settled()) return
        check("the rejected write is still reported after a plain read", widget.service.errorKind, "notfound")
        checkTrue("the report keeps its reason after a plain read", String(widget.service.errorDetail).indexOf("GibtEsNicht") >= 0)
        // A local message must not inherit the write report's stickiness.
        check("the local validation rejects a duplicate", widget.panel.addWord("Neuewelle", "", "") === false, true)
        check("the local message replaces the write report", widget.service.errorKind, "usage")
        widget.service.refreshWords()
        step = 33
        return
      }

      if (step === 33) {
        if (!harness.settled()) return
        checkTrue("a local message does not outlive a successful read", widget.service.hasError === false)
        check("the local validation rejects a duplicate again", widget.panel.addWord("Neuewelle", "", "") === false, true)
        widget.panel.refresh()
        step = 34
        return
      }

      if (step === 34) {
        if (!harness.settled()) return
        checkTrue("an explicit refresh clears a local message", widget.service.hasError === false)
        // The successful half of the add form: fields clear only on a kept add.
        var add = harness.addForm()
        check("the add form has its three fields", add.length, 3)
        if (add.length === 3) {
          add[0].text = "Ritzelwalze"
          add[1].text = "1.1"
          add[2].text = "ritzelt"
        }
        checkTrue("the add form submits against the working fake", widget.panel.loadedContent.submitWord())
        step = 35
        return
      }

      if (step === 35) {
        if (!harness.settled() || harness.wordByText("Ritzelwalze") === null) return
        var add = harness.addForm()
        check("the word field is empty after the kept add", add.length === 3 ? String(add[0].text) : "missing", "")
        check("the weight field is empty after the kept add", add.length === 3 ? String(add[1].text) : "missing", "")
        check("the alias field is empty after the kept add", add.length === 3 ? String(add[2].text) : "missing", "")
        checkTrue("the added word is in the list the panel shows", harness.wordByText("Ritzelwalze") !== null)
        if (add.length === 3) {
          add[0].text = "Zahnkranz"
          add[1].text = ""
          add[2].text = ""
        }
        checkTrue("a second add is accepted", widget.panel.loadedContent.submitWord())
        step = 36
        return
      }

      if (step === 36) {
        if (!harness.settled() || harness.wordByText("Zahnkranz") === null) return
        var add = harness.addForm()
        check("the second add clears the form too", add.length === 3 ? String(add[0].text) : "missing", "")
        // A python setting that cannot be run must be reported, not waited on.
        widget.settings = ({ baseUrl: harness.endpoint, apiPort: 47733, python: "python3-no-such-binary" })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshWords()
        step = 37
        return
      }

      if (step === 37) {
        if (widget.service.busy) return
        checkTrue("a helper that cannot be started is reported", widget.service.hasError === true)
        check("the failure is a local helper failure", widget.service.errorKind, "helper")
        checkTrue("the failure names the interpreter", String(widget.service.errorDetail).indexOf("python3-no-such-binary") >= 0)
        checkTrue("nothing waits on that process", widget.service.refreshing === false && widget.service.writing === false)
        checkTrue("a broken helper does not dim the glyph", widget.unreachable === false)
        var add = harness.addForm()
        check("the add form has its three fields", add.length, 3)
        if (add.length === 3) {
          add[0].text = "Kegelrad"
          add[1].text = "1.2"
          add[2].text = "kegelrad"
        }
        checkTrue("the add form submits", widget.panel.loadedContent.submitWord())
        step = 38
        return
      }

      if (step === 38) {
        if (widget.service.busy) return
        var add = harness.addForm()
        check("a failed add keeps its word in the form", add.length === 3 ? String(add[0].text) : "missing", "Kegelrad")
        check("a failed add keeps its weight in the form", add.length === 3 ? String(add[1].text) : "missing", "1.2")
        checkTrue("the add failure keeps its message", widget.service.errorKind === "helper")
        // The converse: a failed words read must survive a rules read that works.
        widget.settings = ({ baseUrl: harness.noWordsEndpoint, apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshWords()
        step = 39
        return
      }

      if (step === 39) {
        if (!harness.settled() || widget.service.hasError !== true) return
        check("a refused words route is an HTTP failure", widget.service.errorKind, "http")
        check("it sets the transport", widget.service.transport, "http")
        widget.service.refreshRules()
        step = 40
        return
      }

      if (step === 40) {
        if (!harness.settled() || widget.service.rulesFailed !== false) return
        check("the replacements read succeeded here", widget.service.rules.length, 2)
        checkTrue("a good rules read does not clear the words error", widget.service.hasError === true)
        check("it does not clear the transport either", widget.service.transport, "http")
        // A health probe must not erase the failed words read either.
        widget.service.refreshStatus()
        step = 41
        return
      }

      if (step === 41) {
        if (!harness.settled()) return
        check("the health probe answered", widget.service.transport, "connected")
        checkTrue("the failed words read is still reported", widget.service.hasError === true)
        check("the failed words read keeps its kind", widget.service.errorKind, "http")
        checkTrue("the panel still shows the words reason", widget.panel.metaText.indexOf(widget.service.errorDetail) >= 0)
        // A permanently failing local configuration has an answer of its own.
        widget.settings = ({ baseUrl: "http://100.66.1.2:47733", apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshStatus()
        step = 42
        return
      }

      if (step === 42) {
        if (widget.service.busy || widget.service.hasError !== true) return
        check("a refused endpoint is a local failure", widget.service.errorKind, "usage")
        check("the transport reads that as a local fault", widget.service.transport, "local")
        checkTrue("the bar has an answer, not nothing", widget.statusKnown === true)
        checkTrue("the bar shows the local fault", widget.fault === true)
        checkTrue("a local fault is not unreachable", widget.unreachable === false)
        var faultText = strings.t("bar.fault", "")
        var uncheckedText = strings.t("bar.unchecked", "")
        checkTrue("the tooltip names the local problem", faultText !== "" && widget.tooltip.indexOf(faultText) >= 0)
        checkTrue("the tooltip is not the not-checked placeholder", uncheckedText !== "" && widget.tooltip.indexOf(uncheckedText) < 0)
        // A value that starts with a dash has to reach the helper unchanged.
        widget.settings = ({ baseUrl: harness.endpoint, apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        checkTrue("a word starting with a dash is sent", widget.panel.addWord("-Test", "", "-y"))
        step = 43
        return
      }

      if (step === 43) {
        if (!harness.settled() || harness.wordByText("-Test") === null) return
        var dashed = harness.wordByText("-Test")
        check("the dash word arrives unchanged", String(dashed.text), "-Test")
        check("its dash alias arrives unchanged", String(dashed.aliases), "-y")
        // Editing another field must not round the stored weight down.
        checkTrue("a word with three decimals is added", widget.panel.addWord("Feinwelle", "1.333", ""))
        step = 44
        return
      }

      if (step === 44) {
        if (!harness.settled() || harness.wordByText("Feinwelle") === null) return
        var fine = harness.wordByText("Feinwelle")
        check("the read-back keeps three decimals", String(fine.weight), "1.333")
        widget.panel.beginEdit(fine)
        step = 45
        return
      }

      if (step === 45) {
        check("the edit form starts from the stored weight", widget.panel.draftWeight, "1.333")
        widget.panel.draftAliases = "fein welle"
        checkTrue("the alias-only edit is accepted", widget.panel.saveEdit())
        step = 46
        return
      }

      if (step === 46) {
        if (!harness.settled()) return
        var fine = harness.wordByText("Feinwelle")
        check("the alias-only edit keeps the stored weight", fine ? String(fine.weight) : "missing", "1.333")
        check("the alias-only edit lands", fine ? String(fine.aliases) : "missing", "fein welle")
        widget.panel.beginEdit(fine)
        step = 47
        return
      }

      if (step === 47) {
        // Opening the form focuses the word field.
        var field = harness.editFieldFor("Feinwelle")
        checkTrue("opening the edit form focuses it", field !== null && field.focus === true)
        // Typing in the weight field: a read-back must keep the caret there.
        var weightField = harness.formField(strings.t("field.weight", "Weight"))
        checkTrue("the form has a visible weight field", weightField !== null)
        if (weightField !== null) {
          weightField.forceActiveFocus()
          weightField.text = "1.5"
        }
        harness.draftBefore = widget.panel.draftWord
        widget.service.refreshWords()
        step = 48
        return
      }

      if (step === 48) {
        if (!harness.settled()) return
        var weightField = harness.formField(strings.t("field.weight", "Weight"))
        check("a read-back keeps the draft as it was", widget.panel.draftWord, harness.draftBefore)
        checkTrue("a read-back keeps the caret in the weight field", weightField !== null && weightField.focus === true)
        checkTrue("a read-back does not pull the caret into the word field", harness.editFieldFor("Feinwelle").focus !== true)
        checkTrue("the untouched word name is saved with the typed weight", widget.panel.saveEdit())
        step = 49
        return
      }

      if (step === 49) {
        if (!harness.settled()) return
        var fine = harness.wordByText("Feinwelle")
        check("the saved word keeps its name", fine ? String(fine.text) : "missing", "Feinwelle")
        check("the typed weight is saved", fine ? String(fine.weight) : "missing", "1.5")
        widget.panel.beginEdit(fine)
        step = 50
        return
      }

      if (step === 50) {
        // Typing elsewhere must not be dragged into the form either.
        var field = harness.editFieldFor("Feinwelle")
        checkTrue("the form takes the caret when it is opened again", field !== null && field.focus === true)
        harness.draftBefore = widget.panel.draftWord
        harness.searchField().forceActiveFocus()
        widget.service.refreshWords()
        step = 51
        return
      }

      if (step === 51) {
        if (!harness.settled()) return
        check("the search read-back keeps the draft as it was", widget.panel.draftWord, harness.draftBefore)
        checkTrue("a read-back keeps the caret in the search box", harness.searchField().focus === true)
        checkTrue("a read-back does not pull the caret into the edit form", harness.editFieldFor("Feinwelle").focus !== true)
        step = 52
        return
      }

      if (step === 52) {
        // An emptied weight field must say so instead of silently keeping 1.5.
        widget.panel.cancelEdit()
        widget.panel.beginEdit(harness.wordByText("Feinwelle"))
        widget.panel.draftWeight = ""
        checkTrue("an emptied weight is refused", widget.panel.saveEdit() === false)
        check("the refusal is a local message", widget.service.errorKind, "usage")
        check("the refusal names the weight", widget.service.errorDetail, "weight.required")
        checkTrue("nothing was written", widget.service.busy === false)
        widget.panel.cancelEdit()
        widget.service.refreshWords()
        step = 53
        return
      }

      if (step === 53) {
        if (!harness.settled()) return
        var fine = harness.wordByText("Feinwelle")
        check("the stored weight is unchanged", fine ? String(fine.weight) : "missing", "1.5")
        // The delete dialog owns the keyboard: a read-back must not take it back.
        widget.panel.beginEdit(fine)
        step = 54
        return
      }

      if (step === 54) {
        var field = harness.editFieldFor("Feinwelle")
        checkTrue("the form holds the caret again", field !== null && field.focus === true)
        widget.panel.askDelete("Neuewelle")
        check("opening the confirmation clears the tracked field", widget.panel.editFocusField, "")
        widget.service.refreshWords()
        step = 55
        return
      }

      if (step === 55) {
        if (!harness.settled()) return
        check("the confirmation still asks", widget.panel.deleteTarget, "Neuewelle")
        checkTrue("a read-back does not take the caret behind the dialog", harness.editFieldFor("Feinwelle").focus !== true)
        widget.panel.deleteTarget = ""
        // A rejected edit must keep the draft on screen like the add form does.
        var many = []
        for (var i = 0; i < 33; i++) many.push("alias" + i)
        harness.aliasDraft = many.join(", ")
        widget.panel.draftAliases = harness.aliasDraft
        checkTrue("the save with too many aliases is sent", widget.panel.saveEdit())
        check("the form stays open until the reply", widget.panel.editingText, "Feinwelle")
        step = 56
        return
      }

      if (step === 56) {
        if (!harness.settled()) return
        check("the rejected edit keeps the form open", widget.panel.editingText, "Feinwelle")
        check("the rejected edit keeps the typed aliases", widget.panel.draftAliases, harness.aliasDraft)
        check("the rejection is a local failure", widget.service.errorKind, "usage")
        checkTrue("the rejection says what the helper refused", String(widget.service.errorDetail).indexOf("32 aliases") >= 0)
        // Typing while the save is still on its way must not be thrown away.
        var panel = widget.panel
        panel.cancelEdit()
        panel.beginEdit(harness.wordByText("Feinwelle"))
        panel.draftAliases = "saved alias"
        checkTrue("the save is sent", panel.saveEdit())
        panel.draftAliases = "typed after save"
        step = 57
        return
      }

      if (step === 57) {
        if (!harness.settled()) return
        var panel = widget.panel
        check("the confirmed save keeps a form that was typed into", panel.editingText, "Feinwelle")
        check("the typing after the save is kept", panel.draftAliases, "typed after save")
        // A confirmation must not close a form opened for another word.
        panel.cancelEdit()
        panel.beginEdit(harness.wordByText("Neuewelle"))
        panel.draftAliases = "row one"
        checkTrue("the first row's save is sent", panel.saveEdit())
        panel.beginEdit(harness.wordByText("Feinwelle"))
        panel.draftAliases = "row two"
        check("the second row is open for editing", panel.editingText, "Feinwelle")
        step = 58
        return
      }

      if (step === 58) {
        if (!harness.settled()) return
        check("the earlier confirmation leaves the second form alone", widget.panel.editingText, "Feinwelle")
        check("the second draft survives the earlier confirmation", widget.panel.draftAliases, "row two")
        // Two saves in flight: the first reply must close only its own form.
        var panel = widget.panel
        panel.cancelEdit()
        panel.beginEdit(harness.wordByText("Neuewelle"))
        panel.draftAliases = "first"
        checkTrue("row A's save is sent", panel.saveEdit())
        panel.beginEdit(harness.wordByText("Feinwelle"))
        panel.draftAliases = harness.aliasDraft
        checkTrue("row B's save is sent", panel.saveEdit())
        check("row B's form is open while A's write runs", panel.editingText, "Feinwelle")
        step = 59
        return
      }

      if (step === 59) {
        if (!harness.settled()) return
        check("the first reply does not close the second form", widget.panel.editingText, "Feinwelle")
        check("the second form keeps its draft", widget.panel.draftAliases, harness.aliasDraft)
        check("the second save's own rejection is shown", widget.service.errorKind, "usage")
        check("no write reply raced the queue's idle state", harness.repliesWhileIdle, 0)
        checkTrue("each queued write reported its reply", harness.writeReplies >= 2)
        widget.panel.cancelEdit()
        widget.settings = ({ baseUrl: harness.conflictEndpoint, apiPort: 47733 })
        widget.panel.settings = widget.settings
        widget.panel.refresh()
        step = 60
        return
      }

      // The dictionary follow-up requires a visible conflict, not a closed form
      // that treats a different stored value as a confirmed save.
      if (step === 60) {
        if (!harness.settled()) return
        widget.panel.beginEdit(harness.wordByText("Ansible"))
        widget.panel.draftWeight = "2.0"
        checkTrue("the same-count conflict scenario submits an edit", widget.panel.saveEdit())
        step = 61
        return
      }

      if (step === 61) {
        if (!harness.settled()) return
        var ansible = harness.wordByText("Ansible")
        check("the conflict still shows the stored weight", ansible ? ansible.weight : "missing", 1.8)
        var warning = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined && String(item.text).includes("stored weight differs")
        })
        checkTrue("the weight conflict is visible in the panel", warning !== null && harness.shown(warning))
        check("the conflicting edit is not confirmed", widget.panel.editingText, "Ansible")
        widget.panel.cancelEdit()
        widget.settings = ({ baseUrl: harness.unconfirmedEndpoint, apiPort: 47733 })
        widget.panel.settings = widget.settings
        widget.panel.refresh()
        step = 62
        return
      }

      if (step === 62) {
        if (!harness.settled()) return
        widget.panel.beginEdit(harness.wordByText("Ansible"))
        widget.panel.draftWeight = "2.0"
        checkTrue("the lost read-back scenario submits an edit", widget.panel.saveEdit())
        step = 63
        return
      }

      if (step === 63) {
        if (!harness.settled()) return
        var ansible = harness.wordByText("Ansible")
        check("the panel does not guess the stored weight", ansible ? ansible.weight : "missing", 1.5)
        var warning = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined && String(item.text).includes("Write unconfirmed. Refresh")
        })
        checkTrue("the lost read-back is visibly unconfirmed", warning !== null && harness.shown(warning))
        check("the unconfirmed write leaves the edit open", widget.panel.editingText, "Ansible")
        var refresh = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text === strings.t("action.refresh", "Refresh") && item.clicked !== undefined
        })
        checkTrue("the panel offers Refresh after an unconfirmed write", refresh !== null)
        if (refresh !== null) refresh.clicked()
        step = 64
        return
      }

      if (step === 64) {
        if (!harness.settled()) return
        var ansible = harness.wordByText("Ansible")
        check("Refresh reads what was saved", ansible ? ansible.weight : "missing", 2.0)
        checkTrue("the read clears the unconfirmed message", !widget.service.hasError)
        step = 65
        return
      }

      // Design B: the area sidebar, the honest status pages and the review
      // basket. The dictionary stays the only editable area; every other area
      // shows why it is not connected, and where the pinned source documents
      // native settings, that information labelled as source information.
      if (step === 65) {
        var panel = widget.panel
        // Earlier steps intentionally leave drafts behind: the failed add in
        // step 38 keeps its word and weight in the form, and the unconfirmed
        // write in step 63 leaves the Ansible edit open. The basket must show
        // whatever the forms hold, so this tour starts from a clean state and
        // tests the basket's own behaviour from there.
        panel.cancelEdit()
        var cleanAdd = harness.addForm()
        if (cleanAdd.length === 3) {
          cleanAdd[0].text = ""
          cleanAdd[1].text = ""
          cleanAdd[2].text = ""
        }
        check("the panel opens on the Custom Dictionary", panel.area, "dictionary")
        var navIds = ["dashboard", "history", "stats", "speech", "dictionary", "command", "file", "meet", "general"]
        var navCount = 0
        for (var i = 0; i < navIds.length; i++) {
          if (harness.namedItem("areaNav-" + navIds[i]) !== null) navCount++
        }
        check("the sidebar lists all nine areas", navCount, 9)
        var dictionaryNav = harness.namedItem("areaNav-dictionary")
        checkTrue("the dictionary is marked as the current area",
          dictionaryNav !== null && dictionaryNav.selected === true)
        var statusPage = harness.namedItem("areaStatusPage")
        checkTrue("the status page stays hidden in the dictionary",
          statusPage === null || !harness.shown(statusPage))
        check("the review basket starts empty", panel.basketCount, 0)
        step = 66
        return
      }

      if (step === 66) {
        var historyNav = harness.namedItem("areaNav-history")
        checkTrue("the History nav button exists", historyNav !== null)
        historyNav.clicked()
        check("clicking History opens that area", widget.panel.area, "history")
        var status = harness.namedItem("areaStatusPage")
        checkTrue("the status page is shown", status !== null && harness.shown(status))
        var badgeText = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined
            && String(item.text) === strings.t("status.notLinked", "Not remotely configurable today")
        })
        checkTrue("the badge says the area is not remotely configurable",
          badgeText !== null && harness.shown(badgeText))
        var title = harness.namedItem("areaTitle")
        check("the status page is titled with the area",
          title !== null ? title.text : "", strings.t("area.history", "History"))
        var hint = harness.namedItem("areaHintText")
        checkTrue("History says its data stays on the Mac",
          hint !== null && harness.shown(hint) && String(hint.text).indexOf("stays on the Mac") >= 0)
        var wordsTab = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined && item.selected !== undefined
            && String(item.text).indexOf(strings.t("tab.words", "Words")) === 0
        })
        checkTrue("the dictionary tabs are hidden outside the dictionary",
          wordsTab !== null && !harness.shown(wordsTab))
        check("the search box switches to area search", harness.searchField().placeholderText,
          strings.t("field.searchArea", "Search settings in this area"))
        step = 67
        return
      }

      if (step === 67) {
        harness.namedItem("areaNav-file").clicked()
        check("clicking File Transcription opens that area", widget.panel.area, "file")
        check("the file area lists its four source notes", widget.panel.shownNotes.length, 4)
        var notesHeader = harness.namedItem("areaNotesHeader")
        checkTrue("the notes are labelled as source information",
          notesHeader !== null && harness.shown(notesHeader)
            && String(notesHeader.text).indexOf("source information") >= 0)
        var speaker = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined && String(item.text) === "Speaker diarization"
        })
        checkTrue("a source note names its native setting", speaker !== null && harness.shown(speaker))
        var noteSource = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined && String(item.text).indexOf("FileTranscriptionView.swift:315-343") >= 0
        })
        checkTrue("a source note names its source", noteSource !== null && harness.shown(noteSource))
        step = 68
        return
      }

      if (step === 68) {
        var search = harness.searchField()
        search.text = "diarization"
        check("the area search filters the source notes", widget.panel.visibleNotes.length, 2)
        search.text = "zzz-no-match"
        var searchEmpty = harness.namedItem("areaSearchEmpty")
        checkTrue("a search without a match says so",
          searchEmpty !== null && harness.shown(searchEmpty))
        harness.namedItem("areaNav-meet").clicked()
        check("switching areas clears the search", harness.searchField().text, "")
        check("Fluid Meet is open", widget.panel.area, "meet")
        check("Fluid Meet lists its five source notes", widget.panel.shownNotes.length, 5)
        var agentSharing = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined && String(item.text) === "FluidServe agent sharing"
        })
        var meetingAccess = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined && String(item.text) === "Meeting access"
        })
        checkTrue("FluidServe agent sharing is its own entry, not merged with Meeting access",
          agentSharing !== null && meetingAccess !== null && agentSharing !== meetingAccess)
        step = 69
        return
      }

      if (step === 69) {
        harness.namedItem("areaNav-dictionary").clicked()
        checkTrue("back in the dictionary the words are shown", widget.panel.filteredWords.length > 0)
        var addFields = harness.addForm()
        checkTrue("the add form is the last three fields", addFields.length === 3)
        addFields[0].text = "PruefkorbWort"
        check("the typed word becomes a basket entry", widget.panel.basketCount, 1)
        var toggle = harness.namedItem("reviewToggle")
        checkTrue("the footer offers the review basket", toggle !== null)
        checkTrue("the toggle counts the drafts", String(toggle.text).indexOf("(1)") >= 0)
        toggle.clicked()
        checkTrue("the review basket opens", widget.panel.reviewOpen === true)
        var reviewPanel = harness.namedItem("reviewPanel")
        checkTrue("the review basket is shown", reviewPanel !== null && harness.shown(reviewPanel))
        var rowWord = harness.findChild(widget.panel.loadedContent, function(item) {
          return item.text !== undefined && String(item.text) === "PruefkorbWort"
        })
        checkTrue("the basket shows the typed word", rowWord !== null && harness.shown(rowWord))
        var reviewEmpty = harness.namedItem("reviewEmpty")
        checkTrue("a filled basket has no empty state",
          reviewEmpty !== null && !harness.shown(reviewEmpty))
        addFields[0].text = ""
        check("clearing the form empties the basket", widget.panel.basketCount, 0)
        checkTrue("the empty basket says so",
          reviewEmpty !== null && harness.shown(reviewEmpty))
        toggle.clicked()
        checkTrue("the review basket closes again", widget.panel.reviewOpen === false)
        step = 70
        return
      }

      if (step === 70) {
        var panel = widget.panel
        panel.beginEdit(harness.wordByText("Ansible"))
        panel.draftWord = "Andible"
        check("an open edit with a change joins the basket", panel.basketCount, 1)
        panel.draftWord = "Ansible"
        check("reverting the edit leaves the basket", panel.basketCount, 0)
        panel.cancelEdit()
        checkTrue("the dictionary still works after the tour", panel.filteredWords.length > 0)
        // The unconfirmed scenario above leaves the fake endpoint that drops
        // read-backs; the prompt's writes need the normal fake API again.
        widget.settings = ({ baseUrl: harness.endpoint, apiPort: 47733 })
        panel.settings = widget.settings
        panel.refresh()
        step = 71
        return
      }

      // The corrected-word prompt: a suggestion opens the panel, shows the
      // heard and corrected words, and Accept writes the corrected word with
      // the heard spelling as alias through the same helper path. Ignore adds
      // nothing, closing the panel dismisses, and a pair already covered by an
      // alias is not asked about at all.
      if (step === 71) {
        if (!harness.settled()) return
        if (widget.service.watcherRunning !== true) return
        checkTrue("the correction watcher is running", widget.service.watcherRunning === true)
        widget.panel.hide()
        checkTrue("the panel is closed before the suggestion", widget.opened === false)
        widget.service.handleWatcherLine('{"type":"suggestion","id":"suggestion-add","heard":"Wlet","corrected":"Welt"}')
        step = 72
        return
      }

      if (step === 72) {
        if (!harness.settled() || !widget.panel.correctionVisible || !widget.opened) return
        var prompt = harness.namedItem("correctionPrompt")
        checkTrue("a suggestion opens the panel with the prompt",
          widget.opened === true && prompt !== null && harness.shown(prompt))
        var promptText = harness.namedItem("correctionText")
        checkTrue("the prompt names the heard and corrected words",
          promptText !== null && String(promptText.text).indexOf("Wlet") >= 0
            && String(promptText.text).indexOf("Welt") >= 0)
        var addButton = harness.namedItem("correctionAdd")
        var ignoreButton = harness.namedItem("correctionIgnore")
        check("the prompt offers Add to dictionary", addButton !== null ? String(addButton.text) : "missing",
          strings.t("correction.add", "Add to dictionary"))
        check("the prompt offers Ignore", ignoreButton !== null ? String(ignoreButton.text) : "missing",
          strings.t("correction.ignore", "Ignore"))
        check("the add button is enabled", addButton !== null && addButton.enabled === true, true)
        check("nothing was written before the click", harness.wordByText("Welt"), null)
        addButton.clicked()
        step = 73
        return
      }

      if (step === 73) {
        if (!harness.settled() || harness.wordByText("Welt") === null || widget.service.pendingCorrection !== null) return
        var welt = harness.wordByText("Welt")
        check("the accepted correction adds the word", welt !== null ? String(welt.text) : "missing", "Welt")
        check("the heard word is stored as an alias", welt !== null ? String(welt.aliases) : "missing", "wlet")
        var hiddenPrompt = harness.namedItem("correctionPrompt")
        checkTrue("the prompt closes after the kept add", hiddenPrompt === null || !harness.shown(hiddenPrompt))
        checkTrue("a kept add leaves no error", widget.service.hasError === false)
        // An existing word gets the heard spelling merged into its aliases and
        // keeps its weight.
        var fine = harness.wordByText("Feinwelle")
        checkTrue("the existing word is still there", fine !== null)
        harness.wordsBefore = fine ? String(fine.weight) : ""
        widget.service.handleWatcherLine('{"type":"suggestion","id":"suggestion-update","heard":"Feinweler","corrected":"Feinwelle"}')
        step = 74
        return
      }

      if (step === 74) {
        if (!harness.settled() || !widget.panel.correctionVisible) return
        var updateText = harness.namedItem("correctionText")
        checkTrue("the prompt shows the existing word",
          updateText !== null && String(updateText.text).indexOf("Feinweler") >= 0)
        harness.namedItem("correctionAdd").clicked()
        step = 75
        return
      }

      if (step === 75) {
        if (!harness.settled() || widget.service.pendingCorrection !== null) return
        var fine = harness.wordByText("Feinwelle")
        check("the existing word keeps its weight", fine ? String(fine.weight) : "missing", harness.wordsBefore)
        var aliases = fine ? String(fine.aliases) : ""
        checkTrue("the existing word gains the heard alias", aliases.indexOf("feinweler") >= 0)
        checkTrue("the existing alias is kept", aliases.indexOf("saved alias") >= 0)
        var fineCount = 0
        for (var i = 0; i < harness.words().length; i++) {
          if (String(harness.words()[i].text) === "Feinwelle") fineCount++
        }
        check("no second Feinwelle was added", fineCount, 1)
        // Ignore adds nothing.
        widget.service.handleWatcherLine('{"type":"suggestion","id":"suggestion-ignore","heard":"Mausi","corrected":"Maus"}')
        step = 76
        return
      }

      if (step === 76) {
        if (!harness.settled() || !widget.panel.correctionVisible) return
        harness.namedItem("correctionIgnore").clicked()
        checkTrue("ignoring clears the pending suggestion", widget.service.pendingCorrection === null)
        step = 77
        return
      }

      if (step === 77) {
        check("ignoring adds no word", harness.wordByText("Maus"), null)
        var ignoredPrompt = harness.namedItem("correctionPrompt")
        checkTrue("the ignored prompt is hidden", ignoredPrompt === null || !harness.shown(ignoredPrompt))
        // Closing the panel with a prompt up records a dismissal.
        widget.service.handleWatcherLine('{"type":"suggestion","id":"suggestion-dismiss","heard":"Brett","corrected":"Bret"}')
        step = 78
        return
      }

      if (step === 78) {
        if (!harness.settled() || !widget.panel.correctionVisible) return
        var dismissPrompt = harness.namedItem("correctionPrompt")
        checkTrue("the third prompt is shown", dismissPrompt !== null && harness.shown(dismissPrompt))
        widget.panel.hide()
        checkTrue("closing the panel dismisses the pending suggestion", widget.service.pendingCorrection === null)
        var gonePrompt = harness.namedItem("correctionPrompt")
        checkTrue("the dismissed prompt is gone", gonePrompt === null || !harness.shown(gonePrompt))
        check("dismissing adds no word", harness.wordByText("Bret"), null)
        // A pair already covered by an alias is not asked about at all: the
        // panel stays closed and no prompt appears, while the watcher is told
        // the pair is accepted so it does not offer it again.
        widget.service.handleWatcherLine('{"type":"suggestion","id":"suggestion-covered","heard":"wlet","corrected":"Welt"}')
        step = 79
        return
      }

      if (step === 79) {
        if (!harness.settled() || widget.service.pendingCorrection !== null) return
        checkTrue("a covered pair does not open the panel", widget.opened === false)
        var coveredPrompt = harness.namedItem("correctionPrompt")
        checkTrue("a covered pair leaves no prompt", coveredPrompt === null || !harness.shown(coveredPrompt))
        checkTrue("a covered pair leaves the panel error-free", widget.service.hasError === false)
        harness.tally()
        step = 80
        return
      }
    }
  }
}