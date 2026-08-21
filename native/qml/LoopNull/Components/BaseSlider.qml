import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0

Slider {
    id: control

    property string accessibleName: qsTr("滑块")

    implicitWidth: 180
    implicitHeight: Theme.minimumTarget
    focusPolicy: Qt.StrongFocus

    Accessible.name: accessibleName
    Accessible.role: Accessible.Slider

    background: Rectangle {
        x: control.leftPadding
        y: control.topPadding + control.availableHeight / 2 - height / 2
        implicitWidth: 180
        implicitHeight: 4
        width: control.availableWidth
        height: implicitHeight
        radius: height / 2
        color: Theme.borderStrong

        Rectangle {
            width: control.visualPosition * parent.width
            height: parent.height
            color: control.enabled ? Theme.accent : Theme.textDisabled
            radius: height / 2
        }
    }

    handle: Rectangle {
        x: control.leftPadding + control.visualPosition * (control.availableWidth - width)
        y: control.topPadding + control.availableHeight / 2 - height / 2
        implicitWidth: 14
        implicitHeight: 14
        radius: width / 2
        color: control.enabled ? Theme.textPrimary : Theme.textDisabled
        border.width: 2
        border.color: control.pressed ? Theme.accent : Theme.surfacePrimary

        FocusRing {
            anchors.fill: parent
            active: control.activeFocus
        }
    }
}
