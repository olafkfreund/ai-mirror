import Quickshell

ShellRoot {
  AgentOverlay {
    standaloneIndicator: true
    killKey: Quickshell.env("AI_MIRROR_KILL_SWITCH") || "Super+Shift+Escape"
  }
}
