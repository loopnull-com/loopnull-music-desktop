import QtQuick
import LoopNull.Design 1.0

Rectangle {
    id: ring

    property bool active: false

    anchors.margins: -3
    color: "transparent"
    radius: Theme.radiusControl + 3
    border.width: 2
    border.color: Theme.focusRing
    visible: active
    z: Theme.layerFocus
}
