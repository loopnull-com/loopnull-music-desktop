import QtQuick
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

ColumnLayout {
    id: state

    property string title: qsTr("这里暂时没有内容")
    property string description: qsTr("内容可用后会显示在这里。")
    property string actionText: qsTr("浏览歌曲")
    signal actionTriggered

    spacing: Theme.sm
    Accessible.name: title + ". " + description
    Accessible.role: Accessible.Pane

    Image {
        Layout.alignment: Qt.AlignHCenter
        Layout.preferredWidth: Theme.iconLarge
        Layout.preferredHeight: Theme.iconLarge
        source: Icons.songs
        opacity: 0.8
    }

    Text {
        Layout.fillWidth: true
        text: state.title
        color: Theme.textPrimary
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
