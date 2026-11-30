pragma Singleton
import QtQuick

QtObject {
  readonly property int gapsOut: 8
  readonly property int cornerRadius: 8
  function space(value) { return value }
  readonly property QtObject spacing: QtObject {
    readonly property int panelPadding: 16
    readonly property int md: 8
    readonly property int sm: 4
  }
  readonly property QtObject font: QtObject {
    readonly property string menuFamily: "DejaVu Sans"
    readonly property int title: 18
    readonly property int caption: 13
  }
  readonly property QtObject bar: QtObject {
    readonly property int iconCanvas: 24
  }
}
