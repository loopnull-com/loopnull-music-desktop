import QtQuick
import QtQuick.Layouts
import LoopNull.Design 1.0

ColumnLayout {
    id: state

    property string label: qsTr("正在加载曲库")
    property bool running: true

    spacing: Theme.sm
    Accessible.name: label
    Accessible.role: Accessible.Indicator

    Item {
        Layout.alignment: Qt.AlignHCenter
        Layout.preferredWidth: 28
        Layout.preferredHeight: 28

        Rectangle {
            anchors.fill: parent
            radius: width / 2
            color: "transparent"
            border.width: 3
            border.color: Theme.borderStrong

            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.top: parent.top
                width: 5
                height: 8
                radius: width / 2
                color: Theme.accent
            }

            RotationAnimator on rotation {
                running: state.running && !Theme.reducedMotion
                loops: Animation.Infinite
                from: 0
                to: 360
                duration: 900
            }
        }
    }

    Text {
        Layout.alignment: Qt.AlignHCenter
        text: state.label
        color: Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.body
    }
}
