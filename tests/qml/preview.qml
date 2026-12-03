import Quickshell
import QtQuick
import QtQuick.Window
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Renders preview.png: the plugin's real panel content on the shell's popup
// card, with the bar strip and the plugin's glyph above it. It is the shipped
// QML, not a mock-up - only the layer-shell window is replaced (tests/qml/
// KeyboardPanel.qml), because a popup cannot map without a compositor.
//
// Run through tests/render_preview.py.
ShellRoot {
  // A plain Qt Quick window rather than a layer shell one: the offscreen
  // platform has no compositor to map a popup on, but it does have a window,
  // and grabToImage needs one.
  Window {
    id: previewWindow
    width: 520
    height: card.y + card.height + 20
    visible: true
    color: "#0d1013"

  Item {
    id: scene
    anchors.fill: parent
    readonly property int scale: 2

    Rectangle {
      anchors.fill: parent
      color: "#0d1013"
    }

    // The bar strip, with the plugin's glyph where it sits on a right-hand bar.
    Rectangle {
      id: bar
      width: parent.width
      height: 34
      color: Commons.Color.bar.background

      Row {
        anchors.right: parent.right
        anchors.rightMargin: 18
        anchors.verticalCenter: parent.verticalCenter
        spacing: 16

        Repeater {
          model: 3
          Rectangle {
            width: 10
            height: 10
            radius: 2
            color: Qt.darker(Commons.Color.foreground, 2.2)
            anchors.verticalCenter: parent.verticalCenter
          }
        }

        FvGlyph {
          size: 16
          color: Commons.Color.foreground
          anchors.verticalCenter: parent.verticalCenter
        }
      }
    }

    Rectangle {
      id: card
      x: 20
      y: bar.height + 12
      width: parent.width - 40
      height: panel.loadedContentHeight + 28
      radius: Style.cornerRadius
      color: Commons.Color.popups.background
      border.width: 1
      border.color: Commons.Color.popups.border

      FluidVoicePanel {
        id: panel
        x: 14
        y: 14
        anchorItem: anchor
        bar: fakeBar
        settings: ({ baseUrl: Quickshell.env("FLUIDVOICE_TEST_ENDPOINT") || "http://127.0.0.1:47733", apiPort: 47733 })
        pluginDir: Quickshell.env("FLUIDVOICE_PLUGIN_DIR") || ""
        contentWidth: card.width - 28
        contentHeight: card.height - 28
        contentRequested: true
      }
    }

    Item { id: anchor; width: 1; height: 1 }

    QtObject {
      id: fakeBar
      property color foreground: Commons.Color.foreground
      property color barForeground: Commons.Color.foreground
      property color background: Commons.Color.background
      property color urgent: Commons.Color.urgent
      property bool vertical: false
      property int barSize: 34
      property string fontFamily: Style.font.family
      property string position: "top"
    }

    Timer {
      // Opened after the panel exists, so its service sees a real pluginDir.
      interval: 250
      running: true
      repeat: false
      onTriggered: panel.open = true
    }

    Timer {
      interval: 2800
      running: true
      repeat: false
      onTriggered: {
        scene.grabToImage(function(result) {
          var target = Quickshell.env("FLUIDVOICE_PREVIEW_PATH") || "preview.png"
          if (result.saveToFile(target)) console.log("saved " + target)
          else console.log("FAIL could not save " + target)
        }, Qt.size(scene.width * scene.scale, scene.height * scene.scale))
      }
    }
  }
  }
}