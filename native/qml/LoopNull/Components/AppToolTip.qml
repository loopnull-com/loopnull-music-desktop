import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0

ToolTip {
    id: toolTip

    delay: 500
    timeout: 5000
    padding: Theme.xs
    implicitWidth: Math.min(360, Math.max(120, toolTipText.implicitWidth + leftPadding + rightPadding))

    contentItem: Text {
        id: toolTipText
        width: toolTip.availableWidth
        text: toolTip.text
        color: Theme.textPrimary
        font.family: Theme.fontFamily
        font.pixelSize: Theme.caption
        lineHeightMode: Text.FixedHeight
        lineHeight: Theme.lineHeightCaption
        wrapMode: Text.Wrap
    }

    background: Rectangle {
        color: Theme.surfaceElevated
        radius: Theme.radiusSmall
        border.width: 1
        border.color: Theme.borderStrong
    }
}
