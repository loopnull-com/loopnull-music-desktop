import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0

Button {
    id: control

    property url iconSource
    property string navigationKey: ""
    property bool selected: false
    property bool collapsed: false
    property string accessibleName: text

    implicitHeight: Theme.minimumTarget
    implicitWidth: collapsed ? Theme.navigationCollapsedWidth : Theme.navigationWidth
    leftPadding: collapsed ? 0 : Theme.sm
    rightPadding: collapsed ? 0 : Theme.sm
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    Accessible.name: accessibleName
    Accessible.role: Accessible.Button
    Accessible.selected: selected

    Keys.onReturnPressed: control.clicked()
    Keys.onEnterPressed: control.clicked()

    contentItem: RowLayout {
        spacing: Theme.sm

        Item {
            Layout.preferredWidth: control.collapsed ? Theme.navigationCollapsedWidth : Theme.iconLarge
            Layout.preferredHeight: Theme.iconLarge

            Image {
                anchors.centerIn: parent
                width: Theme.iconMedium
                height: Theme.iconMedium
                source: control.iconSource
                opacity: control.enabled ? 1 : 0.35
            }
        }

        Text {
            Layout.fillWidth: true
            visible: !control.collapsed
            text: control.text
            color: control.enabled ? control.selected ? Theme.textPrimary : Theme.textSecondary : Theme.textDisabled
            font.family: Theme.fontFamily
            font.pixelSize: Theme.control
            font.weight: control.selected ? Theme.weightStrong : Theme.weightRegular
            elide: Text.ElideRight
        }
    }

    background: Rectangle {
        color: control.down ? Theme.surfacePressed : control.selected ? Theme.surfaceSelected : control.hovered ? Theme.surfaceHover : "transparent"
        radius: Theme.radiusControl

        Rectangle {
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            width: 3
            height: 24
            radius: width / 2
            color: Theme.accent
            visible: control.selected
        }

        FocusRing {
            anchors.fill: parent
            active: control.activeFocus
        }
    }
}
