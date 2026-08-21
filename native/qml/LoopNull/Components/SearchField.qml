import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0

Control {
    id: control

    property alias text: input.text
    property alias placeholderText: input.placeholderText
    property string accessibleName: qsTr("搜索")
    property bool error: false
    property bool forceFocusVisual: false
    signal accepted
    signal textEdited(string text)
    signal escapePressed

    function takeFocus() {
        input.forceActiveFocus(Qt.ShortcutFocusReason)
        input.selectAll()
    }

    implicitWidth: 320
    implicitHeight: 40

    background: Rectangle {
        color: Theme.surfaceSecondary
        radius: Theme.radiusControl
        border.width: 1
        border.color: control.error ? Theme.danger : input.activeFocus || control.forceFocusVisual ? Theme.focusRing : input.hovered ? Theme.borderStrong : Theme.borderSubtle

        FocusRing {
            anchors.fill: parent
            active: input.activeFocus || control.forceFocusVisual
        }
    }

    contentItem: TextField {
        id: input
        objectName: "formalSearchInput"
        leftPadding: Theme.xl + Theme.xs
        rightPadding: Theme.sm
        topPadding: 0
        bottomPadding: 0
        color: control.error ? Theme.danger : Theme.textPrimary
        placeholderTextColor: Theme.textMuted
        selectionColor: Theme.accent
        selectedTextColor: Theme.accentText
        font.family: Theme.fontFamily
        font.pixelSize: Theme.body
        background: null
        Accessible.name: control.accessibleName
        Accessible.role: Accessible.EditableText
        onAccepted: control.accepted()
        onTextEdited: control.textEdited(text)
        Keys.onEscapePressed: function(event) {
            control.escapePressed()
            event.accepted = true
        }

        Image {
            anchors.left: parent.left
            anchors.leftMargin: Theme.sm
            anchors.verticalCenter: parent.verticalCenter
            width: Theme.iconMedium
            height: Theme.iconMedium
            source: Icons.search
            opacity: input.enabled ? 0.9 : 0.35
        }
    }
}
