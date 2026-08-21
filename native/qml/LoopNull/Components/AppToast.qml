import QtQuick
import QtQuick.Layouts
import LoopNull.Design 1.0

Rectangle {
    id: toast

    property string message: qsTr("已添加到队列")
    property string tone: "neutral"

    implicitWidth: Math.min(360, toastContent.implicitWidth + Theme.lg * 2)
    implicitHeight: Theme.xxl
    color: Theme.surfaceElevated
    radius: Theme.radiusPanel
    border.width: 1
    border.color: tone === "danger" ? Theme.danger : Theme.borderStrong
    z: Theme.layerToast

    Accessible.name: message
    Accessible.role: Accessible.AlertMessage

    RowLayout {
        id: toastContent
        anchors.fill: parent
        anchors.leftMargin: Theme.md
        anchors.rightMargin: Theme.md
        spacing: Theme.sm

        Image {
            Layout.preferredWidth: Theme.iconMedium
            Layout.preferredHeight: Theme.iconMedium
            source: toast.tone === "danger" ? Icons.warning : Icons.check
        }

        Text {
            Layout.fillWidth: true
            text: toast.message
            color: Theme.textPrimary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.body
            elide: Text.ElideRight
        }
    }
}
