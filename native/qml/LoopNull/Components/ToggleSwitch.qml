import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0

Switch {
    id: control

    property string accessibleName: text

    implicitHeight: Theme.minimumTarget
    spacing: Theme.sm
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    Accessible.name: accessibleName
    Accessible.role: Accessible.CheckBox
    Accessible.checked: checked

    indicator: Rectangle {
        implicitWidth: 42
        implicitHeight: 24
        x: control.leftPadding
        y: parent.height / 2 - height / 2
        radius: Theme.radiusPill
        color: control.checked ? control.down ? Theme.accentPressed : Theme.accent : control.down ? Theme.surfacePressed : Theme.surfaceElevated
        border.width: 1
        border.color: control.checked ? Theme.accent : Theme.borderStrong

        Rectangle {
            width: 16
            height: 16
            radius: width / 2
            y: 4
            x: control.checked ? parent.width - width - 4 : 4
            color: control.checked ? Theme.accentText : Theme.textSecondary

            Behavior on x {
                NumberAnimation {
                    duration: Theme.motionFast
                    easing.type: Theme.standardEasing
                }
            }
        }

        FocusRing {
            anchors.fill: parent
            active: control.activeFocus
        }
    }

    contentItem: Text {
        leftPadding: control.indicator.width + control.spacing
        text: control.text
        color: control.enabled ? Theme.textPrimary : Theme.textDisabled
        font.family: Theme.fontFamily
        font.pixelSize: Theme.body
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
}
