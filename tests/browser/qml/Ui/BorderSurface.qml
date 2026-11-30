import QtQuick

Rectangle {
  id: root
  default property alias content: body.data
  property var borderSpec
  property int padding: 0
  border.color: borderSpec ? borderSpec.color : "transparent"
  border.width: borderSpec ? borderSpec.width : 0
  Item { id: body; anchors.fill: parent; anchors.margins: root.padding }
}
