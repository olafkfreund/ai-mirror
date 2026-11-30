import QtQuick
import Quickshell
import Quickshell.Wayland
import "plugin" as Mirror

ShellRoot {
  Mirror.Overlay {}
  PanelWindow {
    anchors { top: true; left: true; right: true }
    implicitHeight: 32
    color: "#303030"
    WlrLayershell.namespace: "fixture-bar"
    Mirror.Widget { width: 32; height: 32 }
  }
}
