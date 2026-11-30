import QtQuick

Item {
  id: root
  property var bar
  property int fixedHeight
  property Component iconComponent
  property string tooltipText
  property bool interactive
  signal pressed
  implicitWidth: fixedHeight
  implicitHeight: fixedHeight
  Loader { anchors.fill: parent; sourceComponent: root.iconComponent }
  MouseArea { anchors.fill: parent; enabled: root.interactive; onClicked: root.pressed() }
}
