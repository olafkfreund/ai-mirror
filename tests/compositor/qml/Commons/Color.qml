pragma Singleton
import QtQuick

QtObject {
  readonly property color urgent: "#ff0000"
  readonly property color foreground: "#ffffff"
  readonly property color accent: "#44aaff"
  readonly property QtObject menu: QtObject {
    readonly property color background: "#eeeeee"
    readonly property color text: "#202020"
    readonly property color selectedText: "#202020"
  }
}
