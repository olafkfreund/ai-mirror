pragma Singleton
import QtQuick

QtObject {
  function surfaceSpec(surface, kind, color, width) {
    return { color: color, width: width }
  }
}
