pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0

Control {
    id: control

    property var model: []
    property int currentIndex: 0
    property string accessibleName: qsTr("分段选择器")
    signal activated(int index, string value)

    implicitHeight: 36
    implicitWidth: segments.implicitWidth + Theme.xxs * 2
    padding: Theme.xxs

    Accessible.name: accessibleName
    Accessible.role: Accessible.Grouping

    background: Rectangle {
        color: Theme.surfaceSecondary
        radius: Theme.radiusControl
        border.width: 1
        border.color: Theme.borderSubtle
    }

    contentItem: RowLayout {
        id: segments
        spacing: Theme.xxs

        Repeater {
            model: control.model

            delegate: Button {
                id: segment
                required property int index
                required property string modelData

                Layout.fillWidth: true
                implicitHeight: 28
                implicitWidth: Math.max(72, segmentLabel.implicitWidth + Theme.lg)
                text: modelData
                hoverEnabled: true
                focusPolicy: Qt.StrongFocus
                Accessible.name: modelData
                Accessible.role: Accessible.RadioButton
                Accessible.checked: segment.index === control.currentIndex

                onClicked: {
                    control.currentIndex = segment.index;
                    control.activated(segment.index, segment.modelData);
                }

                contentItem: Text {
                    id: segmentLabel
                    text: segment.text
                    color: segment.enabled ? segment.index === control.currentIndex ? Theme.textPrimary : Theme.textSecondary : Theme.textDisabled
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.control
                    font.weight: segment.index === control.currentIndex ? Theme.weightStrong : Theme.weightRegular
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }

                background: Rectangle {
                    color: segment.down ? Theme.surfacePressed : segment.index === control.currentIndex ? Theme.surfaceElevated : segment.hovered ? Theme.surfaceHover : "transparent"
                    radius: Theme.radiusSmall

                    FocusRing {
                        anchors.fill: parent
                        active: segment.activeFocus
                    }
                }
            }
        }
    }
}
