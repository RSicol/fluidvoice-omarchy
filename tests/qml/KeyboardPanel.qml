import QtQuick

// Stands in for qs.Ui's KeyboardPanel in the offscreen harness: a layer-shell
// popup can never map without a compositor, so the same property surface is
// provided by a plain Item. Nothing here is shipped.
Item {
  id: root

  required property Item anchorItem
  required property QtObject bar
  property var owner: null
  property int margin: 0
  property int padding: 8
  property int contentWidth: Style.space(320)
  property int contentHeight: Style.space(400)
  property bool open: false
  property Item focusTarget: null
  // Match KeyboardPanel's Item-only default slot; offscreen must reject a
  // nonvisual object there just as the real Omarchy bar does.
  default property alias contentItem: eagerContent.children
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

  // The real KeyboardPanel is a layer-shell popup: the Loader that declares it
  // in BarWidget.qml stays invisible because the popup, not the Loader, is what
  // maps on screen. Offscreen the stand-in is a plain Item, so it makes its host
  // show it instead of inheriting the Loader's placeholder visibility.
  onParentChanged: if (parent) parent.visible = true

  // The real popup keeps its content loaded once it has opened (KeyboardPanel's
  // ensureContent sets contentRequested), so a reopened panel still owns the
  // same search field and fields. Do the same here: unloading on close would
  // make a harness reference to a field point at a destroyed item.
  onOpenChanged: if (open) contentRequested = true

  // Offscreen there is no popup to map; the harness shows the content in place.
  visible: open

  data: [
    Item { id: eagerContent },
    Loader {
      id: contentLoader
      active: root.contentRequested || root.open
      sourceComponent: root.content
      width: root.contentWidth
      height: Math.max(1, root.loadedContentHeight)
    }
  ]
}