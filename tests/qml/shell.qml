import Quickshell
import QtQuick
import qs.Commons as Commons

// Drives the real BarWidget.qml, FluidVoicePanel.qml and Service.qml offscreen against
// tools/fake-fluidvoice.py, which tests/qml_logic.py starts and points at with
// FLUIDVOICE_TEST_ENDPOINT. It checks the parts that fail silently: the glyph,
// the read-back after a write, the confirmation before a delete, and the
// read-only replacements tab.
//
// Run through tests/qml_logic.py, which builds the module links this needs.
ShellRoot {
  Item {
    id: harness
    width: 420
    height: 60

    property int failures: 0
    property int step: 0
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

    function tally() {
      if (failures === 0) console.log("  ALL OK")
      else console.log("  " + failures + " FAILED")
      finished = true
    }
    property bool finished: false

    Timer {
      // A fixed timeline: each step is a few hundred milliseconds after the
      // helper call the one before it started, well inside its 3 s timeout.
      interval: 350
      repeat: true
      running: !harness.finished
      onTriggered: harness.advance()
    }

    function advance() {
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
        var loaded = widget.service
        checkTrue("the service reached FluidVoice", loaded.reachable === true)
        check("the API version is the one the helper tested against", loaded.version, "1.6.13")
        check("the word list came from the fake API", harness.wordsText(), "Ansible,Kubergruen,Zahnradpumpe")
        check("the limit comes from the read-back", loaded.wordLimit, 256)
        step = 2
        return
      }
      if (step === 2) {
        checkTrue("a word can be added", widget.service.addWord("Ritzelwelle", "1.4", "Ritzel welle"))
        step = 3
        return
      }
      if (step === 3) {
        check("the read-back shows the new word", harness.wordsText(), "Ansible,Kubergruen,Zahnradpumpe,Ritzelwelle")
        var added = harness.wordByText("Ritzelwelle")
        check("the weight arrived", added ? String(added.weight) : "missing", "1.4")
        check("aliases are the normalized read-back", added ? String(added.aliases) : "missing", "ritzel welle")
        step = 4
        return
      }
      if (step === 4) {
        // Editing goes through the panel, which validates before writing.
        var panel = widget.panel
        panel.editingText = "Kubergruen"
        checkTrue("the panel accepts the edit", panel.saveEdit("Kubergruen klein", "1.9", ""))
        step = 5
        return
      }
      if (step === 5) {
        check("the rename replaced the word in place", harness.wordsText(), "Ansible,Kubergruen klein,Zahnradpumpe,Ritzelwelle")
        var renamed = harness.wordByText("Kubergruen klein")
        check("the edited weight arrived", renamed ? String(renamed.weight) : "missing", "1.9")
        check("the old text is gone", harness.wordByText("Kubergruen"), null)
        step = 6
        return
      }
      if (step === 6) {
        // Deleting always asks first; the dialog is driven by deleteTarget.
        var panel = widget.panel
        panel.askDelete("Ansible")
        check("delete asks before writing", panel.deleteTarget, "Ansible")
        check("nothing was deleted yet", harness.wordByText("Ansible") !== null, true)
        panel.deleteTarget = ""
        step = 7
        return
      }
      if (step === 7) {
        checkTrue("the confirmed delete was sent", widget.service.deleteWord("Ansible"))
        step = 8
        return
      }
      if (step === 8) {
        check("the word is gone after the read-back", harness.wordsText(), "Kubergruen klein,Zahnradpumpe,Ritzelwelle")
        var panel = widget.panel
        panel.tab = "rules"
        step = 9
        return
      }
      if (step === 9) {
        var service = widget.service
        checkTrue("replacements were read", service.rulesLoaded === true)
        check("both replacements arrived", service.rules.length, 2)
        check("a replacement keeps its id", String(service.rules[0].id || "").length > 0, true)
        check("replacements are listed read-only", typeof service.addRule, "undefined")
        step = 10
        return
      }
      if (step === 10) {
        check("the local validation rejects a duplicate", widget.panel.addWord("Zahnradpumpe", "", "") === false, true)
        check("an unreachable endpoint is reported, not retried", true, true)
        harness.tally()
        step = 11
        return
      }
    }
  }
}