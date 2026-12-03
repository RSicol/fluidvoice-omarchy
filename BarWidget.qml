import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// Bar half of the plugin: the F glyph in the bar and the panel it hosts.
// A thin shell, like the first-party panels: the popup is FluidVoicePanel.qml, the state
// machine is Service.qml, and the network calls live in bin/fvctl.py.
BarWidget {
  id: root
  moduleName: "io.github.rsicol.fluidvoice"

  // Third-party plugins have no OMARCHY_PATH-style root, so resolve our own
  // directory from this file's URL.
  readonly property string pluginDir: decodeURIComponent(String(Qt.resolvedUrl(".")).replace(/^file:\/\//, "")).replace(/\/$/, "")

  // The bar looks for open/close/opened on a bar-widget root, so all three are
  // mirrored off the panel, exactly as the first-party panels do it.
  readonly property var panel: panelLoader.item
  readonly property bool opened: panelLoader.item ? panelLoader.item.open === true : false
  readonly property var service: panelLoader.item ? panelLoader.item.service : null
  readonly property bool statusKnown: service ? service.statusKnown === true : false
  readonly property bool connected: service ? service.transport === "connected" : false
  // Only no answer at all is unreachable. An answer - even a refusal - proves
  // the Mac is there, and a local problem (a helper that cannot run, a wrong
  // endpoint, an argument it rejects) is neither.
  readonly property bool unreachable: service ? (service.transport === "connection" || service.transport === "timeout") : false
  readonly property bool refused: service ? service.transport === "http" : false
  readonly property bool fault: service ? (service.transport === "helper" || service.transport === "local") : false
  readonly property string transportDetail: service ? Model.plain(service.transportDetail) : ""
  readonly property string version: service ? Model.plain(service.version) : ""

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  // Connected reads at full strength, and so does the state before the first
  // health check answered and an answer that refused the request; only a Mac
  // that gave no answer at all dims the same glyph, the way Omarchy's own
  // Tailscale and Dropbox icons do, and the tooltip says why. Nothing in this
  // string is trusted markup: it is neutralized first.
  readonly property color iconColor: root.unreachable ? Qt.darker(root.barForeground, 1.7) : root.barForeground
  readonly property string tooltip: {
    var name = Model.plain(strings.t("bar.tooltip", "FluidVoice dictionary"))
    if (!service) return name
    if (root.fault) return name + " - " + Model.plain(strings.t("bar.fault", "local problem")) + (root.transportDetail === "" ? "" : ": " + root.transportDetail)
    if (!root.statusKnown) return name + " - " + Model.plain(strings.t("bar.unchecked", "not checked yet"))
    if (root.connected) return name + " - " + Model.plain(strings.t("bar.connected", "connected")) + (root.version === "" ? "" : " " + root.version)
    if (root.refused) return name + " - " + Model.plain(strings.t("bar.refused", "answers, but refuses the request")) + (root.transportDetail === "" ? "" : ": " + root.transportDetail) + " - " + Model.plain(strings.t("bar.checkPort", "check the endpoint and the port"))
    if (root.unreachable) return name + " - " + Model.plain(strings.t("bar.unreachable", "unreachable")) + (root.transportDetail === "" ? "" : ": " + root.transportDetail)
    return root.transportDetail === "" ? name : name + " - " + root.transportDetail
  }

  function refresh() {
    if (panelLoader.item && panelLoader.item.refresh) panelLoader.item.refresh()
  }

  function togglePanel() {
    if (panelLoader.item && panelLoader.item.toggle) panelLoader.item.toggle()
  }

  function open() {
    if (panelLoader.item && panelLoader.item.show) panelLoader.item.show()
  }

  function close() {
    if (panelLoader.item && panelLoader.item.close) panelLoader.item.close()
  }

  visible: true
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  // The glyph stays a fixed shape; its color carries the state. Drawing our own
  // shape (FvGlyph) avoids shipping or reusing FluidVoice's app artwork.
  readonly property color barForeground: bar ? bar.foreground : Commons.Color.foreground

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    tooltipText: root.tooltip

    iconComponent: Component {
      FvGlyph {
        size: button.canvasSize
        color: root.iconColor
        opacity: root.unreachable ? 0.75 : 1.0
      }
    }

    onPressed: function(buttonCode) {
      if (buttonCode === Qt.MiddleButton) root.refresh()
      else root.togglePanel()
    }
  }

  Loader {
    id: panelLoader
    active: true
    visible: false
    // Built here rather than from a URL so the panel's required anchorItem and
    // its live bindings exist the moment it is created: the panel has no icon
    // of its own to anchor to, so it gets this widget's button.
    sourceComponent: Component {
      FluidVoicePanel {
        anchorItem: button
        bar: root.bar
        settings: root.settings
        hostWidget: root
        pluginDir: root.pluginDir
      }
    }
  }
}
