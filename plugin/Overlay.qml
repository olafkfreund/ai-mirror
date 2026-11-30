import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons as Commons

// Owns the one confirm dialog. The shell creates an overlay once, but a bar
// widget once per bar, so a dialog in the widget opened three on three
// monitors (#58).
Item {
  id: root
  property var shell: null
  property var manifest: null
  property string omarchyPath: ""
  property var state: null
  readonly property bool pending: state !== null && state.owner === "pending"
  // Display only, like the bar: state.json is the gate, these just follow it (#78).
  readonly property bool agent: state !== null && state.owner === "agent"
  property var audio: null
  readonly property bool currentAudio: agent && audio !== null
                                      && audio.generation === state.generation
  readonly property bool audioRecording: currentAudio && audio.phase === "approved"
  property string wantedMode: ""
  property string appliedMode: ""
  property string runningMode: ""
  function readState(next) {
    state = next
    wantedMode = next && next.owner === "agent" ? "agent" : "desktop"
  }
  function applyCursor() {
    if (!wantedMode || wantedMode === appliedMode || setcursor.running || retryCursor.running) return
    runningMode = wantedMode
    setcursor.command = ["@ai-mirror-cursor@", runningMode]
    setcursor.running = true
  }
  onWantedModeChanged: applyCursor()

  AgentCommand { id: command }
  AgentCommand { id: indicatorCommand }

  AgentConfirmDialog {
    request: root.pending ? root.state.request
      : (root.currentAudio && root.audio.phase === "pending" ? root.audio : null)
    command: command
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

  Timer {
    interval: 400
    repeat: true
    running: root.audioRecording && Quickshell.screens.length > 0
    onTriggered: indicatorCommand.run(["_audio-ui", "visible", String(root.audio.id)])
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

  // Always mapped, so a grant records it as furniture (baseline_layers) and
  // _refuse_new_surfaces never calls it new; Top, the bar's level, so it is
  // no rival _require_layer did not already have (#78). Only the border follows the state.
  Variants {
    model: Quickshell.screens
    PanelWindow {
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
        border.color: Commons.Color.urgent
      }
      Rectangle {
        visible: root.audioRecording
        anchors { top: parent.top; horizontalCenter: parent.horizontalCenter }
        width: captureText.implicitWidth + 32
        height: captureText.implicitHeight + 12
        color: Commons.Color.menu.background
        border.color: Commons.Color.urgent
        Text {
          id: captureText
          anchors.centerIn: parent
          text: "Capturing desktop playback"
          color: Commons.Color.menu.text
          font.bold: true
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
    running: root.state === null
    onTriggered: file.reload()
  }
}
