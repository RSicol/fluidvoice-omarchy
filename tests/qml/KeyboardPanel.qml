import QtQuick

// Stands in for qs.Ui's KeyboardPanel in the offscreen harness: a layer-shell
// popup can never map without a compositor, so the same property surface is
// provided by a plain Item. Nothing here is shipped.
Item {
  id: root

  required property Item anchorItem
  property QtObject bar: null
  property var owner: null
  property int margin: 0
  property int padding: 8
  property int contentWidth: Style.space(320)
  property int contentHeight: Style.space(400)
  property bool open: false
  property Item focusTarget: null
  property Component content: null
  property bool contentRequested: false
  readonly property Item loadedContent: contentLoader.item
  readonly property real loadedContentHeight: contentLoader.item ? contentLoader.item.implicitHeight : 0

  function ensureContent() {
    if (content) contentRequested = true
    return contentLoader.item
  }

  function close() {
    if (owner && "close" in owner) owner.close()
    else open = false
  }

  function fittedContentWidth(width, cap) {
    return cap === undefined ? width : Math.min(width, cap)
  }

  function fittedContentHeight(implicitHeight, cap) {
    return cap === undefined ? implicitHeight : Math.min(implicitHeight, cap)
  }

  // Offscreen there is no popup to map; the harness shows the content in place.
  visible: open

  Loader {
    id: contentLoader
    active: root.contentRequested || root.open
    sourceComponent: root.content
    width: root.contentWidth
    height: Math.max(1, root.loadedContentHeight)
  }
}