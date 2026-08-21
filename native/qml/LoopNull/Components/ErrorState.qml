import QtQuick
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

ColumnLayout {
    id: state

    property string title: qsTr("无法加载此页面")
    property string description: qsTr("请检查曲库位置后重试。")
    property string actionText: qsTr("重试")
    signal actionTriggered

    spacing: Theme.sm
    Accessible.name: title + ". " + description
    Accessible.role: Accessible.AlertMessage

    Image {
        Layout.alignment: Qt.AlignHCenter
        Layout.preferredWidth: Theme.iconLarge
        Layout.preferredHeight: Theme.iconLarge
        source: Icons.warning
    }

    Text {
        Layout.fillWidth: true
        text: state.title
        color: Theme.danger
        font.family: Theme.fontFamily
        font.pixelSize: Theme.sectionTitle
        font.weight: Theme.weightStrong
        horizontalAlignment: Text.AlignHCenter
    }

    Text {
        Layout.fillWidth: true
        text: state.description
        color: Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.body
        wrapMode: Text.Wrap
        horizontalAlignment: Text.AlignHCenter
    }

    SecondaryButton {
        Layout.alignment: Qt.AlignHCenter
        text: state.actionText
        accessibleName: state.actionText
        onClicked: state.actionTriggered()
    }
}
