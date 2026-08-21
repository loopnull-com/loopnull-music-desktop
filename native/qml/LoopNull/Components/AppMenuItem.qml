import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0

MenuItem {
    id: control

    property url iconSource
    property string accessibleName: text

    implicitWidth: 220
    implicitHeight: Theme.minimumTarget
    leftPadding: Theme.sm
    rightPadding: Theme.sm

    Accessible.name: accessibleName
    Accessible.role: Accessible.MenuItem

    contentItem: RowLayout {
        spacing: Theme.sm

        Image {
            Layout.preferredWidth: Theme.iconSmall
            Layout.preferredHeight: Theme.iconSmall
            visible: control.iconSource.toString().length > 0
            source: control.iconSource
        }

        Text {
            Layout.fillWidth: true
            text: control.text
            color: control.enabled ? Theme.textPrimary : Theme.textDisabled
            font.family: Theme.fontFamily
            font.pixelSize: Theme.control
            elide: Text.ElideRight
        }
    }

    background: Rectangle {
        color: control.down ? Theme.surfacePressed : control.highlighted ? Theme.surfaceHover : "transparent"
        radius: Theme.radiusSmall
    }
}
