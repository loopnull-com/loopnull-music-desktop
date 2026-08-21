import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0
import LoopNull.Components 1.0

Dialog {
    id: dialog

    property string message: qsTr("继续前请确认此操作。")
    property string acceptText: qsTr("确认")
    property string rejectText: qsTr("取消")

    modal: true
    closePolicy: Popup.CloseOnEscape
    padding: Theme.lg
    width: 420
    dim: true

    Overlay.modal: Rectangle {
        color: Theme.overlay
    }

    background: Rectangle {
        color: Theme.surfaceElevated
        radius: Theme.radiusDialog
        border.width: 1
        border.color: Theme.borderStrong
        Accessible.name: dialog.title
        Accessible.role: Accessible.Dialog
    }

    header: Text {
        leftPadding: Theme.lg
        rightPadding: Theme.lg
        topPadding: Theme.lg
        text: dialog.title
        color: Theme.textPrimary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.sectionTitle
        font.weight: Theme.weightStrong
    }

    contentItem: Flickable {
        implicitWidth: 320
        implicitHeight: Math.min(dialogMessage.implicitHeight, 280)
        contentWidth: width
        contentHeight: dialogMessage.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        Text {
            id: dialogMessage
            width: parent.width
            text: dialog.message
            color: Theme.textSecondary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.body
            lineHeightMode: Text.FixedHeight
            lineHeight: Theme.lineHeightBody
            wrapMode: Text.Wrap
        }

        ScrollIndicator.vertical: ScrollIndicator { }
    }

    footer: DialogButtonBox {
        padding: Theme.md
        spacing: Theme.xs
        alignment: Qt.AlignRight
        background: Rectangle {
            color: "transparent"
        }

        SecondaryButton {
            text: dialog.rejectText
            onClicked: dialog.reject()
        }

        PrimaryButton {
            text: dialog.acceptText
            onClicked: dialog.accept()
        }
    }
}
