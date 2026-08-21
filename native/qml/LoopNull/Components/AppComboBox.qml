pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0
import LoopNull.Components 1.0

ComboBox {
    id: control

    property string accessibleName: qsTr("选择选项")

    implicitHeight: Theme.buttonHeight
    implicitWidth: 144
    leftPadding: Theme.sm
    rightPadding: Theme.xl
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    Accessible.name: accessibleName
    Accessible.role: Accessible.ComboBox

    contentItem: Text {
        leftPadding: 0
        rightPadding: 0
        text: control.displayText
        color: control.enabled ? Theme.textPrimary : Theme.textDisabled
        font.family: Theme.fontFamily
        font.pixelSize: Theme.control
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }

    indicator: Image {
        x: control.width - width - Theme.sm
        y: (control.height - height) / 2
        width: Theme.iconSmall
        height: Theme.iconSmall
        source: Icons.chevronRight
        rotation: 90
        opacity: control.enabled ? 0.8 : 0.35
    }

    background: Rectangle {
        color: control.down ? Theme.surfacePressed : control.hovered ? Theme.surfaceHover : Theme.surfaceSecondary
        radius: Theme.radiusControl
        border.width: 1
        border.color: control.activeFocus ? Theme.focusRing : Theme.borderSubtle

        FocusRing {
            anchors.fill: parent
            active: control.activeFocus
        }
    }

    popup: Popup {
        y: control.height + Theme.xxs
        width: Math.max(control.width, 168)
        implicitHeight: Math.min(contentItem.implicitHeight + padding * 2, 320)
        padding: Theme.xxs

        contentItem: ListView {
            implicitHeight: contentHeight
            clip: true
            model: control.popup.visible ? control.delegateModel : null
            currentIndex: control.highlightedIndex
            ScrollIndicator.vertical: ScrollIndicator { }
        }

        background: Rectangle {
            color: Theme.surfaceElevated
            radius: Theme.radiusControl
            border.width: 1
            border.color: Theme.borderStrong
        }
    }

    delegate: ItemDelegate {
        id: option
        required property int index
        required property var model

        width: ListView.view ? ListView.view.width : control.width
        implicitHeight: Theme.minimumTarget
        highlighted: control.highlightedIndex === index
        Accessible.name: model[control.textRole]
        Accessible.role: Accessible.MenuItem

        contentItem: Text {
            text: option.model[control.textRole]
            color: option.enabled ? Theme.textPrimary : Theme.textDisabled
            font.family: Theme.fontFamily
            font.pixelSize: Theme.control
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }

        background: Rectangle {
            color: option.down ? Theme.surfacePressed : option.highlighted ? Theme.surfaceHover : "transparent"
            radius: Theme.radiusSmall
        }
    }
}
