import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0

Button {
    id: control

    property url iconSource
    property string accessibleName: ""
    property string visualState: ""
    property bool selected: false
    property bool danger: false
    property int iconSize: Theme.iconMedium

    readonly property bool visuallyHovered: hovered || visualState === "hover"
    readonly property bool visuallyPressed: down || visualState === "pressed"
    readonly property bool visuallyFocused: activeFocus || visualState === "focused"

    implicitWidth: Theme.iconButtonSize
    implicitHeight: Theme.iconButtonSize
    padding: 0
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    Accessible.name: accessibleName
    Accessible.role: Accessible.Button

    Keys.onReturnPressed: control.clicked()
    Keys.onEnterPressed: control.clicked()

    contentItem: Image {
        source: control.iconSource
        width: control.iconSize
        height: control.iconSize
        sourceSize.width: control.iconSize
        sourceSize.height: control.iconSize
        fillMode: Image.PreserveAspectFit
        opacity: control.enabled ? 1 : 0.35
    }

    background: Rectangle {
        color: {
            if (!control.enabled)
                return "transparent";
            if (control.visuallyPressed)
                return Theme.surfacePressed;
            if (control.selected)
                return Theme.surfaceSelected;
            return control.visuallyHovered ? Theme.surfaceHover : "transparent";
        }
        radius: Theme.radiusControl
        border.width: control.danger && control.visuallyHovered ? 1 : 0
        border.color: Theme.danger

        FocusRing {
            anchors.fill: parent
            active: control.visuallyFocused
        }
    }
}
