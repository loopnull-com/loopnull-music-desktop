import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0

Button {
    id: control

    property string variant: "secondary"
    property url iconSource
    property string accessibleName: text
    property string visualState: ""
    property bool selected: false

    readonly property bool visuallyHovered: hovered || visualState === "hover"
    readonly property bool visuallyPressed: down || visualState === "pressed"
    readonly property bool visuallyFocused: activeFocus || visualState === "focused"

    function fillColor() {
        if (!enabled)
            return Theme.surfaceSecondary;
        if (selected)
            return Theme.surfaceSelected;
        if (variant === "primary") {
            if (visuallyPressed)
                return Theme.accentPressed;
            return visuallyHovered ? Theme.accentHover : Theme.accent;
        }
        if (variant === "danger") {
            if (visuallyPressed)
                return Qt.darker(Theme.danger, 1.25);
            return visuallyHovered ? Qt.lighter(Theme.danger, 1.08) : Theme.danger;
        }
        if (visuallyPressed)
            return Theme.surfacePressed;
        return visuallyHovered ? Theme.surfaceHover : Theme.surfaceSecondary;
    }

    function foregroundColor() {
        if (!enabled)
            return Theme.textDisabled;
        return variant === "primary" ? Theme.accentText : Theme.textPrimary;
    }

    implicitHeight: Theme.buttonHeight
    implicitWidth: Math.max(88, buttonContent.implicitWidth + Theme.lg * 2)
    leftPadding: Theme.md
    rightPadding: Theme.md
    topPadding: 0
    bottomPadding: 0
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    Accessible.name: accessibleName
    Accessible.role: Accessible.Button
    Accessible.checked: checkable && checked

    Keys.onReturnPressed: control.clicked()
    Keys.onEnterPressed: control.clicked()

    contentItem: RowLayout {
        id: buttonContent
        spacing: Theme.xs

        Image {
            Layout.preferredWidth: Theme.iconSmall
            Layout.preferredHeight: Theme.iconSmall
            visible: control.iconSource.toString().length > 0
            source: control.iconSource
            fillMode: Image.PreserveAspectFit
            opacity: control.enabled ? 1 : 0.45
        }

        Text {
            Layout.alignment: Qt.AlignVCenter
            text: control.text
            color: control.foregroundColor()
            font.family: Theme.fontFamily
            font.pixelSize: Theme.control
            font.weight: Theme.weightStrong
            elide: Text.ElideRight
        }
    }

    background: Rectangle {
        color: control.fillColor()
        radius: Theme.radiusControl
        border.width: control.variant === "secondary" ? 1 : 0
        border.color: control.visuallyFocused ? Theme.focusRing : Theme.borderSubtle

        Behavior on color {
            ColorAnimation {
                duration: Theme.motionFast
                easing.type: Theme.standardEasing
            }
        }

        FocusRing {
            anchors.fill: parent
            active: control.visuallyFocused
        }
    }
}
