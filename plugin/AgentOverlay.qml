import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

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
  property var audio: null
  readonly property bool currentAudio: agent && audio !== null
                                      && audio.generation === controlState.generation
  readonly property bool audioRecording: currentAudio && audio.phase === "approved"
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
    function confirmationKinds(): string { return "grant playback ask" }
  }

  AgentConfirmDialog {
    request: root.pending ? root.controlState.request
      : (root.currentAsk ? root.ask
      : (root.currentAudio && root.audio.phase === "pending" ? root.audio : null))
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
        border.color: root.appearance.urgent

        Rectangle {
          anchors { top: parent.top; horizontalCenter: parent.horizontalCenter; topMargin: 4 }
          visible: root.audioRecording || (root.standaloneIndicator && root.agent)
          width: indicator.implicitWidth + 24
          height: indicator.implicitHeight + 12
          color: root.appearance.background
          border.color: root.appearance.urgent
          border.width: 2
          radius: root.appearance.radius

          Text {
            id: indicator
            anchors.centerIn: parent
            text: (root.audioRecording ? "Capturing desktop playback" : "AI agent in control")
                  + "  ·  " + root.killKey + " to stop"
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
