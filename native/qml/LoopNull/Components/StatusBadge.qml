import QtQuick
import LoopNull.Design 1.0

Rectangle {
    id: badge

    property string text: qsTr("状态")
    property string tone: "neutral"

    implicitWidth: label.implicitWidth + Theme.sm
    implicitHeight: 22
    radius: Theme.radiusPill
    color: tone === "accent" ? Theme.surfaceSelected : tone === "danger" ? Qt.rgba(Theme.danger.r, Theme.danger.g, Theme.danger.b, 0.14) : tone === "success" ? Qt.rgba(Theme.success.r, Theme.success.g, Theme.success.b, 0.14) : Theme.surfaceSecondary
    border.width: 1
    border.color: tone === "accent" ? Theme.accent : tone === "danger" ? Theme.danger : tone === "success" ? Theme.success : Theme.borderSubtle

    Accessible.name: text
    Accessible.role: Accessible.StaticText

    Text {
        id: label
        anchors.centerIn: parent
        text: badge.text
        color: badge.tone === "accent" ? Theme.accentHover : badge.tone === "danger" ? Theme.danger : badge.tone === "success" ? Theme.success : Theme.textSecondary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.caption
        font.weight: Theme.weightStrong
    }
}
