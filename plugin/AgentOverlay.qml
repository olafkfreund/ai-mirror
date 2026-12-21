import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import Quickshell.Wayland
import "PreviewRule.js" as PreviewRule

// Owns the one confirm dialog. The shell creates an overlay once, but a bar
// widget once per bar, so a dialog in the widget opened three on three
// monitors (#58).
Item {
  id: root
  property bool standaloneIndicator: false
  property string killKey: "Super+Shift+Escape"
  property AgentAppearance appearance: AgentAppearance {}
  property var controlState: null
  readonly property bool pending: controlState !== null && controlState.owner === "pending"
                                  && controlState.request != null
                                  && controlState.request.authorization !== "remote-policy"
  // Display only, like the bar: state.json is the gate, these just follow it (#78).
  readonly property bool agent: controlState !== null && controlState.owner === "agent"
  // Count monitor shares (PreviewRule.screencastDelta): overlapping shares keep the preview hidden.
  property int screencasts: 0
  // The point tool's ring (#143). Not gated on `agent`: pointing needs no grant.
  property var point: null
  property bool pointFresh: false
  readonly property bool hasPoint: point !== null && pointFresh
                                   && Array.isArray(point.box) && point.box.length === 4
  Connections {
    target: Hyprland
    function onRawEvent(event) {
      if (event.name === "activewindow" || event.name === "workspace" || event.name === "focusedmon")
        root.pointFresh = false
      if (event.name !== "screencast") return
      root.screencasts = Math.max(0, root.screencasts + PreviewRule.screencastDelta(event.data))
    }
  }

  property var audio: null
  readonly property bool currentAudio: agent && audio !== null
                                      && audio.generation === controlState.generation
  readonly property bool audioRecording: currentAudio && audio.phase === "approved"
  readonly property bool micRecording: audioRecording && audio.source === "microphone"
  property var target: null
  property bool targetFresh: false
  readonly property bool hasTarget: agent && target !== null && targetFresh
                                    && target.generation === controlState.generation
                                    && Array.isArray(target.box) && target.box.length === 4

  property var ask: null
  readonly property bool currentAsk: agent && ask !== null && ask.phase === "pending"
                                    && ask.generation === controlState.generation
  property string wantedMode: ""
  property string appliedMode: ""
  property string runningMode: ""
  function readState(next) {
    controlState = next
    wantedMode = next && next.owner === "agent" ? "agent" : "desktop"
  }
  function readTarget(next) {
    target = next
    targetHide.stop()
    if (!next || typeof next.until !== "number") {
      targetFresh = false
      return
    }
    const remainingMs = Math.ceil((next.until - Date.now() / 1000) * 1000)
    if (remainingMs > 0) {
      targetFresh = true
      targetHide.interval = remainingMs
      targetHide.restart()
    } else {
      targetFresh = false
    }
  }
  function readPoint(next) {
    point = next
    pointHide.stop()
    if (!next || typeof next.until !== "number") {
      pointFresh = false
      return
    }
    const remainingMs = Math.ceil((next.until - Date.now() / 1000) * 1000)
    if (remainingMs > 0) {
      pointFresh = true
      pointHide.interval = remainingMs
      pointHide.restart()
    } else {
      pointFresh = false
    }
  }
  function applyCursor() {
    if (!wantedMode || wantedMode === appliedMode || setcursor.running || retryCursor.running) return
    runningMode = wantedMode
    setcursor.command = ["@ai-mirror-cursor@", runningMode]
    setcursor.running = true
  }
  onWantedModeChanged: applyCursor()

  AgentCommand { id: dialogCommand }
  AgentCommand { id: indicatorCommand }

  // Read-only, for doctor. confirmationKinds tells an old overlay, whose asks would lapse unseen (#144).
  IpcHandler {
    target: "ai-mirror"
    function confirmationExecutable(): string { return dialogCommand.executable }
    function confirmationKinds(): string { return "grant playback ask point" }
  }

  AgentConfirmDialog {
    request: root.pending ? root.controlState.request
      : (root.currentAsk ? root.ask
      : (root.currentAudio && root.audio.phase === "pending" ? root.audio : null))
    handoff: root.controlState && root.controlState.owner === "handoff" ? root.controlState.handoff : null
    command: dialogCommand
    appearance: root.appearance
    killKey: root.killKey
  }

  FileView {
    id: audioFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/audio.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.audio = JSON.parse(String(text() || "")) } catch (e) { root.audio = null }
    }
    onLoadFailed: root.audio = null
  }

  Timer {
    interval: 1000
    repeat: true
    running: root.agent && root.audio === null
    onTriggered: audioFile.reload()
  }

  // Speech (#142): the record carries its own expiry, so a crashed speaker's badge clears on the clock.
  property var speech: null
  property real now: Date.now() / 1000
  readonly property bool speaking: agent && speech !== null && speech.generation === controlState.generation
                                   && speech.phase === "playing" && now < speech.expires

  FileView {
    id: speechFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/speech.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.speech = JSON.parse(String(text() || "")) } catch (e) { root.speech = null }
    }
    onLoadFailed: root.speech = null
  }

  Timer {
    interval: 1000
    repeat: true
    running: root.agent
    onTriggered: {
      root.now = Date.now() / 1000
      if (root.speech === null) speechFile.reload()
    }
  }

  FileView {
    id: askFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/ask.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.ask = JSON.parse(String(text() || "")) } catch (e) { root.ask = null }
    }
    onLoadFailed: root.ask = null
  }

  Timer {
    interval: 1000
    repeat: true
    running: root.agent && root.ask === null
    onTriggered: askFile.reload()
  }

  Timer {
    interval: 400
    repeat: true
    running: root.audioRecording && Quickshell.screens.length > 0
    onTriggered: indicatorCommand.run(["_audio-ui", "visible", String(root.audio.id), root.micRecording ? "microphone" : "playback"])
  }

  // A watch needs no grant, so none of this follows root.agent (#145).
  property var watch: null
  readonly property bool watching: watch !== null && watch.phase === "watching" && now < watch.expires_at

  FileView {
    id: watchFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/watch.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      root.now = Date.now() / 1000
      try { root.watch = JSON.parse(String(text() || "")) } catch (e) { root.watch = null }
    }
    onLoadFailed: root.watch = null
  }

  Timer {
    interval: 1000
    repeat: true
    running: root.watch === null
    onTriggered: watchFile.reload()
  }

  // A crashed server writes nothing more, so the clock alone hides its chip.
  Timer {
    interval: 1000
    repeat: true
    running: root.watch !== null && root.watch.phase === "watching"
    onTriggered: root.now = Date.now() / 1000
  }

  FileView {
    id: targetFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/target.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.readTarget(JSON.parse(String(text() || ""))) } catch (e) { root.readTarget(null) }
    }
    onLoadFailed: root.readTarget(null)
  }

  Timer {
    id: targetHide
    repeat: false
    onTriggered: root.targetFresh = false
  }

  Timer {
    interval: 250
    repeat: true
    running: root.agent && root.target === null
    onTriggered: targetFile.reload()
  }

  FileView {
    id: pointFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/point.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.readPoint(JSON.parse(String(text() || ""))) } catch (e) { root.readPoint(null) }
    }
    onLoadFailed: root.readPoint(null)
  }

  Timer {
    id: pointHide
    repeat: false
    onTriggered: root.pointFresh = false
  }

  Timer {
    interval: 250
    repeat: true
    running: root.point === null
    onTriggered: pointFile.reload()
  }

  FileView {
    id: file
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/ai-mirror/state.json"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      try { root.readState(JSON.parse(String(text() || ""))) } catch (e) { root.readState(null) }
    }
    onLoadFailed: root.readState(null)
  }

  // Re-checks on exit: a change that arrived while hyprctl ran is applied now.
  Process {
    id: setcursor
    onExited: function(code) {
      if (code === 0) {
        root.appliedMode = root.runningMode
        root.applyCursor()
      } else {
        root.appliedMode = ""
        retryCursor.restart()
      }
    }
  }
  Timer { id: retryCursor; interval: 3000; onTriggered: root.applyCursor() }

  // Always mapped, so a grant records it as furniture (baseline_surfaces) and
  // _refuse_new_surfaces never calls it new; Top, the bar's level, so it is
  // no rival _require_layer did not already have (#78). Only the border follows the state.
  Variants {
    model: Quickshell.screens
    PanelWindow {
      id: frame
      required property var modelData
      screen: modelData
      anchors { top: true; bottom: true; left: true; right: true }
      color: "transparent"
      exclusionMode: ExclusionMode.Ignore
      mask: Region {}
      WlrLayershell.namespace: "omarchy-ai-mirror-frame"
      WlrLayershell.layer: WlrLayer.Top
      WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
      Rectangle {
        anchors.fill: parent
        color: "transparent"
        border.width: root.agent ? 4 : 0
        border.color: root.appearance.urgent

        PreviewView {
          controlState: root.controlState
          focusedOutput: frame.screen != null && Hyprland.focusedMonitor?.name === frame.screen.name
          screencasts: root.screencasts
          appearance: root.appearance
        }

        Rectangle {
          visible: root.hasTarget
          x: root.hasTarget ? root.target.box[0] - modelData.x : 0
          y: root.hasTarget ? root.target.box[1] - modelData.y : 0
          width: root.hasTarget ? root.target.box[2] : 0
          height: root.hasTarget ? root.target.box[3] : 0
          color: "transparent"
          border.width: 3
          border.color: root.appearance.urgent
          radius: root.appearance.radius
        }

        // Drawn only on the screen holding the box's centre, so a label never spills onto a neighbour.
        Item {
          id: mark
          readonly property var box: root.hasPoint ? root.point.box : [0, 0, 0, 0]
          readonly property real cx: box[0] + box[2] / 2 - modelData.x
          readonly property real cy: box[1] + box[3] / 2 - modelData.y
          visible: root.hasPoint && cx >= 0 && cx < parent.width && cy >= 0 && cy < parent.height
          anchors.fill: parent

          Rectangle {
            id: ring
            x: mark.box[0] - modelData.x - 4
            y: mark.box[1] - modelData.y - 4
            width: mark.box[2] + 8
            height: mark.box[3] + 8
            color: "transparent"
            border.width: 3
            border.color: root.appearance.selected
            radius: root.appearance.radius

            Rectangle {
              anchors { fill: parent; margins: -1 }
              color: "transparent"
              border.width: 1
              border.color: root.appearance.background
              radius: root.appearance.radius
            }
          }

          Rectangle {
            x: Math.max(0, Math.min(ring.x, mark.width - width))
            // Clamped: a full-height target leaves room on neither side, so the label overlaps it instead.
            y: Math.max(0, Math.min(mark.height - height,
                                    ring.y + ring.height > mark.height - 40 ? ring.y - height - 4 : ring.y + ring.height + 4))
            width: pointLabel.implicitWidth + 16
            height: pointLabel.implicitHeight + 8
            color: root.appearance.background
            border.width: 1
            border.color: root.appearance.selected
            radius: root.appearance.radius

            Text {
              id: pointLabel
              anchors.centerIn: parent
              text: root.hasPoint ? String(root.point.label || "") : ""
              textFormat: Text.PlainText
              color: root.appearance.foreground
              font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize }
            }
          }
        }

        Rectangle {
          id: indicatorChip
          anchors { top: parent.top; horizontalCenter: parent.horizontalCenter; topMargin: 4 }
          visible: root.audioRecording || root.speaking || (root.standaloneIndicator && root.agent)
          width: indicator.implicitWidth + 24
          height: indicator.implicitHeight + 12
          color: root.micRecording ? root.appearance.urgent : root.appearance.background
          border.color: root.appearance.urgent
          border.width: 2
          radius: root.appearance.radius

          Text {
            id: indicator
            anchors.centerIn: parent
            text: (root.micRecording ? "Recording microphone"
                   : root.audioRecording ? "Capturing desktop playback"
                   : root.speaking ? "Agent speaking" : "AI agent in control")
                  + "  ·  " + root.killKey + " to stop"
            textFormat: Text.PlainText
            color: root.micRecording ? root.appearance.background : root.appearance.foreground
            font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize; bold: true }
          }
        }

        // Its place is fixed under the indicator, shown or not.
        Rectangle {
          anchors { top: indicatorChip.bottom; horizontalCenter: parent.horizontalCenter; topMargin: 4 }
          visible: root.watching
          width: watchText.implicitWidth + 24
          height: watchText.implicitHeight + 12
          color: root.appearance.background
          border.color: root.appearance.urgent
          border.width: 2
          radius: root.appearance.radius

          Text {
            id: watchText
            anchors.centerIn: parent
            text: root.watching ? "Watching for " + root.watch.kind + "  ·  "
                  + Math.ceil((root.watch.expires_at - root.now) / 60) + " min left  ·  "
                  + root.killKey + " to stop" : ""
            textFormat: Text.PlainText
            color: root.appearance.foreground
            font { family: root.appearance.fontFamily; pixelSize: root.appearance.bodySize; bold: true }
          }
        }
      }
    }
  }

  // The state file only exists after first use; retry until it does, then
  // inotify takes over. Without this a shell started before the first request
  // never sees one, and every request lapses unanswered (#58 review).
  Timer {
    interval: 3000
    repeat: true
    running: root.controlState === null
    onTriggered: file.reload()
  }
}
