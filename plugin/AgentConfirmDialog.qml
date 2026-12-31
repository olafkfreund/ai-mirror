import QtQuick
import Quickshell
import Quickshell.Wayland
import Quickshell.Hyprland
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
  property AgentAppearance appearance: AgentAppearance {}
  required property string killKey
  property var handoff: null
  property var request: null        // {id, by, since, expires} from state.json, or null
  property var command: null        // the Widget's Command; one process at a time is plenty
  readonly property bool opened: request !== null
  readonly property bool playback: request !== null && typeof request.seconds === "number"
  readonly property bool microphone: playback && request.source === "microphone"
  // An ask (#144): one risky action waits for a yes. It keeps the grant either way.
  readonly property bool asking: request !== null && typeof request.reason === "string"
  property bool ready: false
  property bool pointerArmed: false
  property var pointerStart: null
  property string armedFor: ""      // the request id the flags belong to
  property double now: Date.now() / 1000
  readonly property int secondsLeft: request ? Math.max(0, Math.round(request.expires - now)) : 0

  function answer(mode, via, key, mods) {
    if (!command || !request) return
    if (playback) {
      command.run(["_audio-ui", mode, String(request.id), microphone ? "microphone" : "playback"])
      return
    }
    var argv = [asking ? "_ask-ui" : "control", mode, String(request.id), "--via", via]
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

    Rectangle {
      anchors.centerIn: parent
      width: Math.min(root.appearance.width, parent.width - root.appearance.outerGap * 2)
      height: content.implicitHeight + root.appearance.padding * 2
      color: root.appearance.background
      radius: root.appearance.radius
      border.color: root.appearance.urgent
      border.width: root.appearance.borderWidth

      Item {
        id: keys
        anchors.fill: parent
        anchors.margins: root.appearance.padding
        focus: true
        Keys.onPressed: function (event) {
          var a = ConfirmKeys.decide({ ready: root.ready }, event.key, event.modifiers, event.isAutoRepeat)
          if (a) root.answer(a, "dialog-key", event.key, event.modifiers)
          event.accepted = true
        }

        Column {
          id: content
          anchors.fill: parent
          spacing: root.appearance.spacing

          Text {
            width: parent.width
            text: root.microphone ? "Allow microphone recording?"
                : root.playback ? "Allow desktop playback capture?"
                : root.asking ? "Let the agent do this?" : "Let an AI agent use this desktop?"
            color: root.appearance.foreground
            font { family: root.appearance.fontFamily; pixelSize: root.appearance.titleSize; bold: true }
            textFormat: Text.PlainText
          }
          Text {
            // What the agent is about to press. The name comes from an app, so it is shown as typed.
            width: parent.width
            visible: root.asking
            wrapMode: Text.Wrap
            text: root.asking ? root.request.role + ": " + root.request.name : ""
            color: root.appearance.foreground
            font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize; bold: true }
            textFormat: Text.PlainText
          }
          Text {
            width: parent.width
            wrapMode: Text.WordWrap
            text: root.asking
                ? root.request.reason + "\n\nNo, or no answer, means it is not done. The agent keeps control; "
                  + root.killKey + " takes it back.  ·  expires in " + root.secondsLeft + "s"
                : root.microphone
                ? "Record " + root.request.seconds + " seconds from the microphone. It hears everyone in the room. "
                  + root.killKey + " stops it. This request expires in " + root.secondsLeft + "s."
                : root.playback
                ? "Capture " + root.request.seconds + " seconds of desktop playback, including other apps and calls. "
                  + root.killKey + " stops it. This request expires in " + root.secondsLeft + "s."
                : "It will have your keyboard and mouse, and can do anything you can do. "
                + root.killKey + " takes it back at any moment.\n\n"
                + "Asked by: " + (root.request ? root.request.by : "") + "  ·  expires in "
                + root.secondsLeft + "s"
            color: root.appearance.foreground
            font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize }
            textFormat: Text.PlainText
          }
          Text {
            width: parent.width
            visible: !root.ready
            text: "Keys pressed now deny this."
            color: root.appearance.foreground
            font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize }
            textFormat: Text.PlainText
          }
          Row {
            spacing: root.appearance.spacing
            Text {
              text: "  Deny (Esc)  "
              textFormat: Text.PlainText
              color: root.appearance.selected
              font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize; bold: true }
              padding: root.appearance.smallGap
              MouseArea { anchors.fill: parent; onClicked: root.answer("deny", "dialog-click") }
            }
            Text {
              text: "  Allow (A)  "
              textFormat: Text.PlainText
              color: root.appearance.urgent
              font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize }
              padding: root.appearance.smallGap
              MouseArea { anchors.fill: parent; onClicked: if (root.pointerArmed) root.answer("confirm", "dialog-click") }
            }
          }
        }
      }
    }
  }

  Variants {
    model: root.handoff ? Quickshell.screens : []
    PanelWindow {
      id: card
      required property var modelData
      property string clickedId: ""
      screen: modelData
      anchors { top: true; right: true }
      implicitWidth: Math.min(root.appearance.width, modelData.width)
      implicitHeight: message.implicitHeight
      color: root.appearance.background
      exclusionMode: ExclusionMode.Ignore
      WlrLayershell.namespace: "omarchy-ai-mirror-handoff"
      WlrLayershell.layer: WlrLayer.Overlay
      WlrLayershell.keyboardFocus: WlrKeyboardFocus.OnDemand

      Text {
        id: message
        width: parent.width
        padding: root.appearance.padding
        wrapMode: Text.Wrap
        color: root.appearance.urgent
        text: "The agent asks you to: " + (root.handoff ? root.handoff.reason : "")
              + ". To give control back, click here and press A. To end it, click here and press Esc"
        textFormat: Text.PlainText
        font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize }
        MouseArea {
          anchors.fill: parent
          onClicked: if (root.handoff) {
            card.clickedId = root.handoff.id
            message.forceActiveFocus()
          }
        }
        Keys.onPressed: function(event) {
          if (!root.handoff || card.clickedId !== root.handoff.id) return
          var answer = ConfirmKeys.decide({ ready: true }, event.key, event.modifiers, event.isAutoRepeat)
          if (answer === "confirm") root.command.run(["control", "resume", "--id", card.clickedId])
          else if (answer === "deny" && event.key === Qt.Key_Escape) root.command.run(["control", "off"])
          event.accepted = true
        }
      }
    }
  }
}
