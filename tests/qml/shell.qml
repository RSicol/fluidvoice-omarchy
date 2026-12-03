import Quickshell
import QtQuick
import qs.Commons as Commons

// Drives the real BarWidget.qml, FluidVoicePanel.qml and Service.qml offscreen against
// tools/fake-fluidvoice.py, which tests/qml_logic.py starts and points at with
// FLUIDVOICE_TEST_ENDPOINT. It checks the parts that fail silently: the glyph,
// the read-back after a write, the confirmation before a delete, the read-only
// replacements tab, and that an open edit form keeps what was typed while the
// read-backs of a delete, an add and a manual refresh still land.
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
    property string endpoint: Quickshell.env("FLUIDVOICE_TEST_ENDPOINT") || ""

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
      settings: ({})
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

    // The edit field of a row, found the way a user would: the text field that
    // shows that word is the one sitting in the row's edit form.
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
        if (node.visible === false) return false
        node = node.parent
      }
      return true
    }

    function editFieldFor(text) {
      return findChild(widget.panel ? widget.panel.loadedContent : null, function(item) {
        return item.text !== undefined && item.placeholderText !== undefined
          && String(item.text).indexOf(text) === 0 && harness.shown(item)
      })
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
        if (!harness.settled() || widget.service.reachable !== true || words().length !== 3) return
        var loaded = widget.service
        checkTrue("the service reached FluidVoice", loaded.reachable === true)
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
        // Deleting always asks first; the dialog is driven by deleteTarget.
        if (!harness.settled()) return
        var panel = widget.panel
        panel.askDelete("Ansible")
        check("delete asks before writing", panel.deleteTarget, "Ansible")
        check("nothing was deleted yet", harness.wordByText("Ansible") !== null, true)
        panel.deleteTarget = ""
        step = 7
        return
      }

      if (step === 7) {
        if (!harness.settled()) return
        checkTrue("the confirmed delete was sent", widget.service.deleteWord("Ansible"))
        step = 8
        return
      }

      if (step === 8) {
        if (!harness.settled() || harness.wordByText("Ansible") !== null) return
        check("the word is gone after the read-back", harness.wordsText(), "Kubergruen klein,Zahnradpumpe,Ritzelwelle")
        var panel = widget.panel
        panel.tab = "rules"
        step = 9
        return
      }

      if (step === 9) {
        var service = widget.service
        if (!harness.settled() || service.rules.length !== 2) return
        checkTrue("replacements were read", service.rulesLoaded === true)
        check("both replacements arrived", service.rules.length, 2)
        check("a replacement keeps its id", String(service.rules[0].id || "").length > 0, true)
        check("replacements are listed read-only", typeof service.addRule, "undefined")
        step = 10
        return
      }

      if (step === 10) {
        if (!harness.settled()) return
        check("the local validation rejects a duplicate", widget.panel.addWord("Zahnradpumpe", "", "") === false, true)
        var panel = widget.panel
        panel.tab = "words"
        panel.show()
        step = 11
        return
      }

      if (step === 11) {
        if (!harness.settled() || widget.panel.loadedContent === null) return
        var panel = widget.panel
        var service = widget.service
        checkTrue("the panel polls while nothing is being edited", service.polling === true)
        panel.beginEdit(harness.wordByText("Zahnradpumpe"))
        check("the edit form opens on that row", panel.editingText, "Zahnradpumpe")
        check("the form starts from the read-back word", panel.draftWord, "Zahnradpumpe")
        check("the form starts from the read-back weight", panel.draftWeight, "1")
        step = 12
        return
      }

      if (step === 12) {
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the edit field shows the read-back word", field !== null ? String(field.text) : "missing", "Zahnradpumpe")
        checkTrue("the edit field takes the input focus", field !== null && field.focus === true)
        if (field !== null) field.text = "Zahnradpumpe zwei"
        check("typing reaches the panel's edit state", widget.panel.draftWord, "Zahnradpumpe zwei")
        checkTrue("the periodic re-read pauses while a row is being edited", widget.service.polling === false)
        step = 13
        return
      }

      if (step === 13) {
        // Cancel and reopen the same row: the form has to show the row again,
        // or Save would write something other than what the user sees.
        var panel = widget.panel
        panel.cancelEdit()
        check("cancel closes the edit form", panel.editingText, "")
        panel.beginEdit(harness.wordByText("Zahnradpumpe"))
        step = 14
        return
      }

      if (step === 14) {
        var field = harness.editFieldFor("Zahnradpumpe")
        check("reopening shows the row's current word", field !== null ? String(field.text) : "missing", "Zahnradpumpe")
        check("reopening resets the draft to the row's word", widget.panel.draftWord, "Zahnradpumpe")
        checkTrue("reopening takes the input focus", field !== null && field.focus === true)
        if (field !== null) field.text = "Zahnradpumpe zwei"
        step = 15
        return
      }

      if (step === 15) {
        // A user write while the form is open: the read-back must still land.
        var panel = widget.panel
        panel.askDelete("Ritzelwelle")
        check("delete asks before writing", panel.deleteTarget, "Ritzelwelle")
        panel.deleteTarget = ""
        checkTrue("the confirmed delete was sent", widget.service.deleteWord("Ritzelwelle"))
        step = 16
        return
      }

      if (step === 16) {
        if (!harness.settled() || harness.wordByText("Ritzelwelle") !== null) return
        check("the deleted word is gone from the list the panel shows", harness.wordsText(), "Kubergruen klein,Zahnradpumpe")
        check("the form stayed open", widget.panel.editingText, "Zahnradpumpe")
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the typed word survives the delete's read-back", widget.panel.draftWord, "Zahnradpumpe zwei")
        check("the re-created field shows the typed word", field !== null ? String(field.text) : "missing", "Zahnradpumpe zwei")
        checkTrue("the re-created field takes the input focus", field !== null && field.focus === true)
        step = 17
        return
      }

      if (step === 17) {
        checkTrue("a word can be added while the form is open", widget.panel.addWord("Neuewelle", "", ""))
        step = 18
        return
      }

      if (step === 18) {
        if (!harness.settled() || harness.wordByText("Neuewelle") === null) return
        check("the added word is in the list the panel shows", harness.wordsText(), "Kubergruen klein,Zahnradpumpe,Neuewelle")
        check("the form stayed open after the add", widget.panel.editingText, "Zahnradpumpe")
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the re-created field still shows the typed word", field !== null ? String(field.text) : "missing", "Zahnradpumpe zwei")
        checkTrue("the re-created field keeps the input focus", field !== null && field.focus === true)
        harness.rowsBefore = widget.panel.filteredWords
        widget.panel.refresh()
        checkTrue("a manual refresh reads the list while the form is open", widget.service.refreshing === true)
        step = 19
        return
      }

      if (step === 19) {
        if (!harness.settled()) return
        checkTrue("the manual refresh takes effect while the form is open", widget.panel.filteredWords !== harness.rowsBefore)
        var field = harness.editFieldFor("Zahnradpumpe")
        check("the field still shows the typed word after the refresh", field !== null ? String(field.text) : "missing", "Zahnradpumpe zwei")
        checkTrue("the field still takes the input focus after the refresh", field !== null && field.focus === true)
        checkTrue("the form saves what it shows", widget.panel.saveEdit())
        step = 20
        return
      }

      if (step === 20) {
        if (!harness.settled() || harness.wordByText("Zahnradpumpe zwei") === null) return
        check("the saved rename is the one the form showed", harness.wordsText(), "Kubergruen klein,Zahnradpumpe zwei,Neuewelle")
        checkTrue("the periodic re-read resumes once the edit is closed", widget.service.polling === true)
        step = 21
        return
      }

      if (step === 21) {
        if (!harness.settled()) return
        checkTrue("the panel is error-free before the endpoint changes", widget.service.hasError === false)
        // A closed port must be reported as a connection failure, not hidden
        // behind a parse error and not retried.
        widget.settings = ({ baseUrl: "http://127.0.0.1:1", apiPort: 47733 })
        if (widget.panel) widget.panel.settings = widget.settings
        widget.service.refreshStatus()
        step = 22
        return
      }

      if (step === 22) {
        if (!harness.settled() || widget.service.hasError !== true) return
        checkTrue("an unreachable endpoint is reported", widget.service.hasError === true)
        check("the failure is a connection failure", widget.service.errorKind, "connection")
        checkTrue("the service does not claim the Mac is reachable", widget.service.reachable === false)
        checkTrue("the failure names the endpoint that refused", String(widget.service.errorDetail).length > 0)
        step = 23
        return
      }

      if (step === 23) {
        if (!harness.settled()) return
        check("the same failure is still shown, not retried away", widget.service.errorKind, "connection")
        checkTrue("nothing is being retried in the background", widget.service.busy === false)
        harness.tally()
        step = 24
        return
      }
    }
  }
}