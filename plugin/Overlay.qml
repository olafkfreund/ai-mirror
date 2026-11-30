import QtQuick
import qs.Commons
import qs.Commons as Commons

AgentOverlay {
  property var shell: null
  property var manifest: null
  property string omarchyPath: ""

  appearance: AgentAppearance {
    width: Style.space(620)
    outerGap: Style.gapsOut
    padding: Style.spacing.panelPadding
    spacing: Style.spacing.md
    smallGap: Style.spacing.sm
    radius: Style.cornerRadius
    borderWidth: Math.max(1, Style.space(2))
    background: Commons.Color.menu.background
    foreground: Commons.Color.menu.text
    selected: Commons.Color.menu.selectedText
    urgent: Commons.Color.urgent
    fontFamily: Style.font.menuFamily
    titleSize: Math.round(Style.font.title * 1.4)
    bodySize: Math.round(Style.font.caption * 1.3)
  }
}
