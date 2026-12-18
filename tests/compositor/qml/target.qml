import QtQuick
import Quickshell

FloatingWindow {
  id: target
  title: "ai-mirror fixture"
  implicitWidth: 400
  implicitHeight: 250
  color: "#204060"
  Rectangle {
    x: 24; y: 24; width: 120; height: 32
    color: "#f0f0f0"
    Text { anchors.centerIn: parent; text: "Open menu" }
    MouseArea { anchors.fill: parent; onClicked: menu.visible = true }
  }
  PopupWindow {
    id: menu
    visible: false
    anchor.window: target
    anchor.rect: Qt.rect(24, 24, 120, 32)
    anchor.edges: Edges.Bottom | Edges.Left
    anchor.gravity: Edges.Bottom | Edges.Right
    implicitWidth: 120
    implicitHeight: 32
    color: "#ffffff"
    Text { anchors.centerIn: parent; text: "Choose item" }
    MouseArea {
      anchors.fill: parent
      onClicked: {
        target.title = "popup-chosen"
        menu.visible = false
      }
    }
  }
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
