import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

PanelWindow {
  id: toast
  visible: false
  screen: Quickshell.screens.find(screen => screen.name === "FIXTURE") ?? null
  anchors { top: true; right: true }
  implicitWidth: 160
  implicitHeight: 32
  exclusionMode: ExclusionMode.Ignore
  WlrLayershell.namespace: "fixture-toast"
  WlrLayershell.layer: WlrLayer.Overlay
  WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
  color: "#f0f0f0"
  Text { anchors.centerIn: parent; text: "Fixture toast" }

  FileView {
    id: trigger
    path: "/run/ai-mirror-fixture/toast"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: toast.visible = true
    onLoadFailed: toast.visible = false
  }
  Timer {
    interval: 250
    repeat: true
    running: true
    onTriggered: trigger.reload()
  }
}
