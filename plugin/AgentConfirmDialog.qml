import QtQuick
import Quickshell
import Quickshell.Wayland
import Quickshell.Hyprland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "ConfirmKeys.js" as ConfirmKeys

// The human's half of the control gate: an agent asking for the desktop puts a
// request in the state file, and this is where it is answered.
//
// Deny is the default in every direction — Escape, Return, any key typed at
// it in the first second, and the window closing under a lapsed request all
// deny. After that one-second grace A allows; a click counts only after the
// pointer has moved (ConfirmKeys.js, #48). Nothing here decides anything:
// both buttons run the CLI, and the state file is what actually changes.
Item {
  id: root
  property var request: null        // {id, by, since, expires} from state.json, or null
  property var command: null        // the Widget's Command; one process at a time is plenty
  readonly property bool opened: request !== null
  readonly property bool playback: request !== null && typeof request.seconds === "number"
  property bool ready: false
  property bool pointerArmed: false
  property var pointerStart: null
  property string armedFor: ""      // the request id the flags belong to
  property double now: Date.now() / 1000
  readonly property int secondsLeft: request ? Math.max(0, Math.round(request.expires - now)) : 0

  function answer(mode, via, key, mods) {
    if (!command || !request) return
    if (playback) {
      command.run(["_audio-ui", mode, String(request.id)])
      return
    }
    var argv = ["control", mode, String(request.id), "--via", via]
    if (via === "dialog-key") argv.push("--key", String(key), "--mods", String(mods))
    command.run(argv)
  }

  Timer { id: grace; interval: 1000; onTriggered: root.ready = true }

  Timer {
    interval: 500
    repeat: true
    running: root.opened
    onTriggered: root.now = Date.now() / 1000
  }

  // Per request, not per opening: a second `control agent` while one is pending
  // replaces the request without closing the dialog, and the second must get
  // its own full second. A request that vanishes (a half-written state file
  // reads as none) starts over when it returns, so the second is continuous.
  onRequestChanged: if (!request) {
    armedFor = ""
    ready = false
    grace.stop()
  } else if (request.id !== armedFor) {
    armedFor = request.id
    ready = false
    grace.restart()
    pointerArmed = false
    pointerStart = null
    Qt.callLater(function () { keys.forceActiveFocus() })
  }

  PanelWindow {
    visible: root.opened
    screen: {
      var monitor = Hyprland.focusedMonitor
      for (var i = 0; i < Quickshell.screens.length; i++)
        if (monitor && Quickshell.screens[i].name === monitor.name) return Quickshell.screens[i]
      return null
    }
    anchors { top: true; bottom: true; left: true; right: true }
    color: "transparent"
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.namespace: "omarchy-ai-mirror-confirm"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      acceptedButtons: Qt.NoButton
      onPositionChanged: function (m) {
        if (!root.pointerStart) root.pointerStart = { x: m.x, y: m.y }
        else if (Math.hypot(m.x - root.pointerStart.x, m.y - root.pointerStart.y) > 8)
          root.pointerArmed = true
      }
    }

    BorderSurface {
      anchors.centerIn: parent
      width: Math.min(Style.space(620), parent.width - Style.gapsOut * 2)
      height: content.implicitHeight + Style.spacing.panelPadding * 2
      color: Commons.Color.menu.background
      radius: Style.cornerRadius
      borderSpec: Border.surfaceSpec("menu", "border", Commons.Color.urgent, Math.max(1, Style.space(2)))
      padding: Style.spacing.panelPadding

      Item {
        id: keys
        anchors.fill: parent
        focus: true
        Keys.onPressed: function (event) {
          var a = ConfirmKeys.decide({ ready: root.ready }, event.key, event.modifiers, event.isAutoRepeat)
          if (a) root.answer(a, "dialog-key", event.key, event.modifiers)
          event.accepted = true
        }

        Column {
          id: content
          anchors.fill: parent
          spacing: Style.spacing.md

          Text {
            width: parent.width
            text: root.playback ? "Allow desktop playback capture?" : "Let an AI agent use this desktop?"
            color: Commons.Color.menu.text
            font { family: Style.font.menuFamily; pixelSize: Math.round(Style.font.title * 1.4); bold: true }
            textFormat: Text.PlainText
          }
          Text {
            width: parent.width
            wrapMode: Text.WordWrap
            text: root.playback
                ? "Capture " + root.request.seconds + " seconds of desktop playback, including other apps and calls. "
                  + "Super+Shift+Escape stops it. This request expires in " + root.secondsLeft + "s."
                : "It will have your keyboard and mouse, and can do anything you can do. "
                + "Super+Shift+Escape takes it back at any moment.\n\n"
                + "Asked by: " + (root.request ? root.request.by : "") + "  ·  expires in "
                + root.secondsLeft + "s"
            color: Commons.Color.menu.text
            font { family: Style.font.menuFamily; pixelSize: Math.round(Style.font.caption * 1.3) }
            textFormat: Text.PlainText
          }
          Text {
            width: parent.width
            visible: !root.ready
            text: "Keys pressed now deny this."
            color: Commons.Color.menu.text
            font { family: Style.font.menuFamily; pixelSize: Math.round(Style.font.caption * 1.3) }
            textFormat: Text.PlainText
          }
          Row {
            spacing: Style.spacing.md
            Text {
              text: "  Deny (Esc)  "
              color: Commons.Color.menu.selectedText
              font { family: Style.font.menuFamily; pixelSize: Math.round(Style.font.caption * 1.3); bold: true }
              padding: Style.spacing.sm
              MouseArea { anchors.fill: parent; onClicked: root.answer("deny", "dialog-click") }
            }
            Text {
              text: "  Allow (A)  "
              color: Commons.Color.urgent
              font { family: Style.font.menuFamily; pixelSize: Math.round(Style.font.caption * 1.3) }
              padding: Style.spacing.sm
              MouseArea { anchors.fill: parent; onClicked: if (root.pointerArmed) root.answer("confirm", "dialog-click") }
            }
          }
        }
      }
    }
  }
}
