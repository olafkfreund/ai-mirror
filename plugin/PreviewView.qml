import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import Quickshell.Wayland
import "PreviewRule.js" as PreviewRule

Item {
  id: root
  required property var controlState
  required property bool focusedOutput
  required property int screencasts
  required property AgentAppearance appearance

  anchors { left: parent.left; bottom: parent.bottom }
  // Keep every pixel inside the rectangle masked by the capture tools.
  width: Math.min(336, parent.width)
  height: Math.min(336, parent.height)
  clip: true
  visible: decision !== "none"

  property bool hidden: false
  property bool overlayLoaded: false
  property double now: Date.now() / 1000
  readonly property HyprlandToplevel toplevel: {
    const address = PreviewRule.normalize(controlState?.preview?.address)
    if (!address || !focusedOutput) return null
    return Hyprland.toplevels.values.find(window =>
      PreviewRule.normalize(window.address) === address) ?? null
  }
  readonly property string decision: focusedOutput
    ? PreviewRule.decide(controlState, now, hidden, screencasts, toplevel) : "none"

  Timer {
    interval: 250
    repeat: true
    running: root.focusedOutput && root.controlState?.owner === "agent"
    triggeredOnStart: true
    onTriggered: root.now = Date.now() / 1000
  }

  FileView {
    id: overlayFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/overlay.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      root.overlayLoaded = true
      try { root.hidden = JSON.parse(String(text()))?.preview_hidden === true }
      catch (e) { root.hidden = false }
    }
    onLoadFailed: {
      root.overlayLoaded = false
      root.hidden = false
    }
  }

  Timer {
    interval: 1000
    repeat: true
    running: root.focusedOutput && root.controlState?.owner === "agent" && !root.overlayLoaded
    onTriggered: overlayFile.reload()
  }

  ScreencopyView {
    id: capture
    anchors.centerIn: parent
    captureSource: root.decision === "live" ? root.toplevel.wayland : null
    live: root.decision === "live"
    paintCursor: false
    constraintSize: Qt.size(Math.min(320, root.width), Math.min(320, root.height))
    visible: live && hasContent
  }

  Rectangle {
    anchors.centerIn: parent
    width: Math.min(320, root.width, message.implicitWidth + 24)
    height: Math.min(320, root.height, message.implicitHeight + 16)
    visible: root.visible && !capture.visible
    color: root.appearance.background
    radius: root.appearance.radius

    Text {
      id: message
      anchors.centerIn: parent
      width: Math.max(0, parent.width - 24)
      horizontalAlignment: Text.AlignHCenter
      text: {
        switch (root.decision) {
          case "live": return "Window not rendered while hidden"
          case "placeholder:private": return "Private window"
          case "placeholder:password": return "Password field"
          default: return "Window preview unavailable"
        }
      }
      elide: Text.ElideRight
      textFormat: Text.PlainText
      color: root.appearance.foreground
      font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize }
    }
  }
}
