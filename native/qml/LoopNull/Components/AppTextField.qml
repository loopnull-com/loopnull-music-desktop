import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0

Control {
    id: control

    property alias text: input.text
    property alias placeholderText: input.placeholderText
    property string accessibleName: qsTr("文本输入框")
    property string errorMessage: ""
    property bool forceFocusVisual: false

    implicitWidth: 280
    implicitHeight: errorMessage.length > 0 ? 62 : 40

    contentItem: Item {
        TextField {
            id: input
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            height: 40
            leftPadding: Theme.sm
            rightPadding: Theme.sm
            color: Theme.textPrimary
            placeholderTextColor: Theme.textMuted
            selectionColor: Theme.accent
            selectedTextColor: Theme.accentText
            font.family: Theme.fontFamily
            font.pixelSize: Theme.body
            Accessible.name: control.accessibleName
            Accessible.role: Accessible.EditableText
            background: Rectangle {
                color: Theme.surfaceSecondary
                radius: Theme.radiusControl
                border.width: 1
                border.color: control.errorMessage.length > 0 ? Theme.danger : input.activeFocus || control.forceFocusVisual ? Theme.focusRing : input.hovered ? Theme.borderStrong : Theme.borderSubtle

                FocusRing {
                    anchors.fill: parent
                    active: input.activeFocus || control.forceFocusVisual
                }
            }
        }

        Text {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            visible: control.errorMessage.length > 0
            text: control.errorMessage
            color: Theme.danger
            font.family: Theme.fontFamily
            font.pixelSize: Theme.caption
            elide: Text.ElideRight
            Accessible.name: text
            Accessible.role: Accessible.StaticText
        }
    }
}
