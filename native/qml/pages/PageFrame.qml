pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import LoopNull.Design 1.0

FocusScope {
    id: page

    required property string pageTitle
    required property string purpose
    default property alias pageContent: contentHost.data

    Accessible.name: pageTitle + ". " + purpose
    Accessible.role: Accessible.Pane

    function takeFocus() {
        page.forceActiveFocus(Qt.TabFocusReason)
    }

    Rectangle {
        anchors.fill: parent
        color: Theme.windowBackground

        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: page.width < 760 ? Theme.md : Theme.lg
            anchors.rightMargin: page.width < 760 ? Theme.md : Theme.lg
            anchors.topMargin: Theme.md
            anchors.bottomMargin: Theme.lg
            spacing: Theme.md

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: purposeText.implicitHeight + Theme.md * 2
                color: Theme.surfaceSecondary
                radius: Theme.radiusPanel
                border.width: 1
                border.color: Theme.borderSubtle

                Text {
                    id: purposeText
                    anchors.fill: parent
                    anchors.margins: Theme.md
                    text: page.purpose
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.body
                    lineHeightMode: Text.FixedHeight
                    lineHeight: Theme.lineHeightBody
                    wrapMode: Text.Wrap
                    Accessible.name: text
                    Accessible.role: Accessible.StaticText
                }
            }

            Item {
                id: contentHost
                Layout.fillWidth: true
                Layout.fillHeight: true
            }
        }
    }
}
