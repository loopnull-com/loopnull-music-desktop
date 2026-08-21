import QtQuick
import LoopNull.Design 1.0

Rectangle {
    id: cover

    property url source
    property string accessibleName: qsTr("专辑封面不可用")

    implicitWidth: Theme.coverRow
    implicitHeight: Theme.coverRow
    color: Theme.surfaceElevated
    radius: Theme.radiusSmall
    clip: true
    border.width: 1
    border.color: Theme.borderSubtle

    Accessible.name: accessibleName
    Accessible.role: Accessible.Graphic

    Image {
        id: artwork
        anchors.fill: parent
        visible: cover.source.toString().length > 0 && status !== Image.Error
        source: cover.source
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
    }

    Image {
        anchors.centerIn: parent
        width: Math.max(18, parent.width * 0.46)
        height: width
        visible: cover.source.toString().length === 0 || artwork.status === Image.Error
        source: Icons.brandMark
        fillMode: Image.PreserveAspectFit
        opacity: 0.78
    }
}
