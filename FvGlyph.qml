import QtQuick
import QtQuick.Shapes
import "Model.js" as Model

// The plugin's own glyph: a badge outline with an F, drawn from the paths in
// Model.js and mirrored in icons/fluidvoice.svg. It is deliberately not
// FluidVoice's app icon, which belongs to that app; this is a shape we drew.
Item {
  id: root

  property color color: "white"
  property real size: 16
  // Draw the badge frame around the F: the panel's hero wants it, the bar does
  // not, because the letter alone reads better at 12px.
  property bool badge: false

  implicitWidth: size
  implicitHeight: size

  Shape {
    id: shape
    width: 24
    height: 24
    readonly property real factor: Math.min(root.width, root.height) / 24
    scale: factor
    transformOrigin: Item.TopLeft
    x: (root.width - 24 * factor) / 2
    y: (root.height - 24 * factor) / 2
    preferredRendererType: Shape.CurveRenderer

    ShapePath {
      // ShapePath has no `visible`; an invisible path is a transparent one.
      fillColor: root.badge ? root.color : "transparent"

      strokeColor: "transparent"
      fillRule: ShapePath.OddEvenFill
      PathSvg { path: Model.glyphBadgePath() }
    }

    ShapePath {
      fillColor: root.color
      strokeColor: "transparent"
      PathSvg { path: Model.glyphPath() }
    }
  }
}