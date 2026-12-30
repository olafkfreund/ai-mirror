import QtQuick
import Quickshell.Io

// A small state file that the program replaces as a whole. Quickshell's watcher can miss the second of two quick
// replacements (48 of 600 pairs, #189), so every change is followed by one more read. fresh() fires only for text
// that differs from the last: a repeated read must not bring back what the person dismissed.
FileView {
  id: root
  property int settleMs: 200
  property var last: null
  signal fresh(string body)

  property Timer settle: Timer { interval: root.settleMs; onTriggered: root.reload() }

  watchChanges: true
  printErrors: false
  onFileChanged: { reload(); settle.restart() }
  onLoaded: {
    const body = String(text() || "")
    if (body === last) return
    last = body
    fresh(body)
  }
  onLoadFailed: last = null
}
