import QtQuick
import Quickshell
import Quickshell.Io
import qs.Ui
import qs.Commons
import qs.Commons as Commons

// Warns, in the bar, while an agent may drive the desktop; click to stop.
//
// Icon and colour only, no caps banner. That follows omarchy's own
// ScreenRecording indicator, which signals a live recording the same way, and
// it gives back the width a 13-character label was taking on a bar that
// already carries twenty widgets. Nothing is lost: the tooltip still says who
// is driving and since when, and the mark is unmistakable at a glance.
BarWidget {
  id: root
  moduleName: "olafkfreund.ai-mirror"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight
  property var state: null
  readonly property bool on: state !== null && state.owner === "agent"
  readonly property bool pending: state !== null && state.owner === "pending"
                                  && state.request != null && state.request.authorization !== "remote-policy"
  // Looking is not driving, so it is steady rather than the red pulse -- but it
  // is the theme's accent at full strength, not the dimmed foreground, so it can
  // be seen without hovering. Stale ten seconds after the last look.
  property double lastLook: 0
  property double now: Date.now() / 1000
  property string observationMode: "paused"
  property bool observationMissing: true
  readonly property bool watching: !root.on && root.observationMode !== "paused" && root.now - root.lastLook < 10
  readonly property string observationHint:
    root.observationMode === "paused" ? "Observation paused. Right-click to resume."
      : root.observationMode === "grant-only" ? "Observation requires control. Right-click to pause."
      : "Observation allowed. Right-click to pause."

  AgentCommand { id: command }
  AgentCommand { id: observationCommand }
  AgentCommand { id: previewCommand }

  FileView {
    id: observationFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/observation.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      root.observationMissing = false
      root.observationMode = "paused"
      try {
        const policy = JSON.parse(String(text()))
        const modes = ["normal", "grant-only"]
        if (policy && Number.isInteger(policy.revision) && policy.revision > 0
            && modes.includes(policy.resume_mode)
            && (policy.mode === "paused" || policy.mode === policy.resume_mode))
          root.observationMode = policy.mode
      } catch (e) {}
    }
    onLoadFailed: function(error) {
      root.observationMissing = error === FileViewError.FileNotFound
      root.observationMode = root.observationMissing ? "normal" : "paused"
    }
  }
  Timer {
    interval: 3000
    repeat: true
    running: root.observationMissing
    onTriggered: observationFile.reload()
  }

  FileView {
    id: looks
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/watching"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: root.lastLook = parseFloat(String(text() || "0")) || 0
    onLoadFailed: root.lastLook = 0
  }
  Timer {
    interval: 1000
    repeat: true
    running: root.lastLook > 0
    onTriggered: root.now = Date.now() / 1000
  }

  FileView {
    id: file
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/state.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.state = JSON.parse(String(text() || "")) } catch (e) { root.state = null }
    }
    onLoadFailed: root.state = null
  }
  // ponytail: the state file only exists after first use; retry until it does, then inotify takes over
  Timer {
    interval: 3000
    repeat: true
    running: root.state === null
    onTriggered: file.reload()
  }

  // Live control is the one state worth interrupting someone for, so it is the
  // only one that moves. A still mark in a busy bar is easy to walk past.
  SequentialAnimation on opacity {
    running: root.on
    loops: Animation.Infinite
    alwaysRunToEnd: true
    NumberAnimation { from: 1.0; to: 0.5; duration: 700; easing.type: Easing.InOutSine }
    NumberAnimation { from: 0.5; to: 1.0; duration: 700; easing.type: Easing.InOutSine }
  }

  BarIconButton {
    id: button
    bar: root.bar
    fixedHeight: root.barSize

    // A drawn mark instead of `text`: the robot glyph this used to set is also
    // skal.bar's and sits beside the shell's own agents robot. See AgentMark.
    iconComponent: Component {
      Item {
        AgentMark {
          id: mark
          anchors.centerIn: parent
          iconSize: Style.bar.iconCanvas * 0.92
          color: root.on
                 ? (root.bar ? root.bar.urgent : Commons.Color.urgent)
                 : root.watching
                   ? Commons.Color.accent
                   : (root.bar ? root.bar.barForeground : Commons.Color.foreground)
          active: root.on
          opacity: root.on || root.watching || root.observationMode === "paused" ? 1.0 : (root.pending ? 0.8 : 0.45)
          Behavior on opacity { NumberAnimation { duration: 160 } }
        }
        Text {
          anchors.right: mark.right
          anchors.bottom: mark.bottom
          visible: root.observationMode === "paused"
          text: "Ⅱ"
          font.pixelSize: Math.max(7, mark.iconSize / 2)
          color: mark.color
        }
      }
    }

    interactive: !command.busy || !observationCommand.busy
    tooltipText: (root.on
      ? "An AI agent controls keyboard and mouse (since " + root.state.since + "). Left-click to stop."
      : root.pending
        ? "An agent is asking to use this desktop. Answer the dialog."
        : root.watching
          ? "An agent is reading the screen. It cannot type or click."
          : "ai-mirror: agent control is off. Left-click to ask for agent control.")
      + " " + root.observationHint
      + " Middle-click to toggle preview."
      + (command.error || observationCommand.error || previewCommand.error ? " " + (command.error || observationCommand.error || previewCommand.error) : "")
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.LeftButton)
        command.run(["control", root.on ? "off" : "agent"])
      else if (mouseButton === Qt.RightButton)
        observationCommand.toggleObservation(root.observationMode === "paused")
      else if (mouseButton === Qt.MiddleButton)
        previewCommand.run(["preview", "toggle"])
    }
  }
}
