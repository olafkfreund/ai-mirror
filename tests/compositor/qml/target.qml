import QtQuick
import Quickshell

FloatingWindow {
  title: "ai-mirror fixture"
  implicitWidth: 400
  implicitHeight: 250
  color: "#204060"
  TextInput {
    anchors.centerIn: parent
    width: parent.width * 0.8
    color: "white"
    focus: true
    onActiveFocusChanged: console.log("fixture focus", activeFocus)
    Keys.onPressed: event => {
      if (!event.isAutoRepeat) console.log(event.key === Qt.Key_F8 ? "fixture F8 down" : "fixture down", event.key)
    }
    Keys.onReleased: event => {
      if (!event.isAutoRepeat) console.log(event.key === Qt.Key_F8 ? "fixture F8 up" : "fixture up", event.key)
    }
    onTextChanged: console.log("fixture text", text)
  }
}
