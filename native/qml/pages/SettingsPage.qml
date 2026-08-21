pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

PageFrame {
    id: page

    required property var playbackController
    required property var desktopIntegrationController
    required property string runtimeModeName
    required property string applicationVersion
    required property string dataLocationLabel
    readonly property bool supportsSearch: false
    readonly property string searchText: ""
    readonly property var modeOptions: [
        { "label": qsTr("顺序播放（按当前队列顺序）"), "value": "sequential" },
        { "label": qsTr("随机播放"), "value": "shuffle" },
        { "label": qsTr("单曲循环"), "value": "repeat_one" }
    ]
    readonly property var closeBehaviorOptions: [
        { "label": qsTr("关闭到系统托盘"), "value": "close_to_tray" },
        { "label": qsTr("退出 LoopNull Music"), "value": "exit" }
    ]
    signal noticeRequested(string message, string tone)

    pageTitle: qsTr("设置")
    purpose: qsTr("管理播放、声音与 Windows 桌面行为；设置修改后立即保存。")

    function applySearchText(unusedText) { }
    function clearSearch() { }
    function clearSelection() { }
    function takeFocus() { settingsFlick.forceActiveFocus(Qt.TabFocusReason) }

    function modeIndex(value) {
        for (let index = 0; index < modeOptions.length; ++index) {
            if (modeOptions[index].value === value)
                return index
        }
        return 0
    }

    function closeBehaviorIndex(value) {
        for (let index = 0; index < closeBehaviorOptions.length; ++index) {
            if (closeBehaviorOptions[index].value === value)
                return index
        }
        return 0
    }

    function runtimeLabel(value) {
        if (value === "Source")
            return qsTr("源码运行")
        if (value === "Portable")
            return qsTr("便携运行")
        if (value === "Installed")
            return qsTr("已安装运行")
        return value
    }

    Flickable {
        id: settingsFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: settingsColumn.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        focus: true
        Accessible.name: qsTr("设置选项")
        Accessible.role: Accessible.Pane
        ScrollIndicator.vertical: ScrollIndicator { }

        ColumnLayout {
            id: settingsColumn
            width: settingsFlick.width
            spacing: Theme.sm

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 220
                color: Theme.surfacePrimary
                radius: Theme.radiusPanel
                border.width: 1
                border.color: Theme.borderSubtle

                GridLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.md
                    columns: 3
                    columnSpacing: Theme.md
                    rowSpacing: Theme.xs

                    ColumnLayout {
                        Layout.columnSpan: 3
                        Layout.fillWidth: true
                        spacing: 0
                        Text { text: qsTr("播放与声音"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong }
                        Text { text: qsTr("音量、静音和播放模式会自动保存；重启后恢复媒体位置，但不会自动发声。" ); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                    }

                    Text { text: qsTr("音量"); color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.body }
                    BaseSlider {
                        id: settingsVolume
                        objectName: "settingsVolumeSlider"
                        Layout.fillWidth: true
                        from: 0
                        to: 1
                        stepSize: 0.01
                        accessibleName: qsTr("设置音量 %1%").arg(Math.round(value * 100))
                        Binding on value {
                            value: page.playbackController.volume
                            when: !settingsVolume.pressed
                            restoreMode: Binding.RestoreBindingOrValue
                        }
                        onMoved: {
                            settingsVolumeCommit.pendingValue = value
                            if (!settingsVolumeCommit.running)
                                settingsVolumeCommit.start()
                        }
                        onPressedChanged: {
                            if (!pressed) {
                                settingsVolumeCommit.stop()
                                page.playbackController.setVolume(value)
                            }
                        }
                    }
                    Text { text: qsTr("%1%").arg(Math.round(settingsVolume.value * 100)); color: Theme.textMuted; font.family: Theme.numericFontFamily; font.pixelSize: Theme.body }

                    Text { text: qsTr("静音"); color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.body }
                    ToggleSwitch {
                        id: muteSwitch
                        objectName: "settingsMuteSwitch"
                        Layout.columnSpan: 2
                        text: checked ? qsTr("已静音") : qsTr("正常输出")
                        accessibleName: checked ? qsTr("取消静音") : qsTr("开启静音")
                        Binding on checked {
                            value: page.playbackController.muted
                            restoreMode: Binding.RestoreBindingOrValue
                        }
                        onClicked: page.playbackController.setMuted(checked)
                    }

                    Text { text: qsTr("播放模式"); color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.body }
                    AppComboBox {
                        id: playbackModeBox
                        objectName: "settingsPlaybackModeBox"
                        Layout.columnSpan: 2
                        Layout.fillWidth: true
                        model: page.modeOptions
                        textRole: "label"
                        currentIndex: page.modeIndex(page.playbackController.playbackMode)
                        accessibleName: qsTr("播放模式，当前 %1").arg(displayText)
                        onActivated: function(index) {
                            if (!page.playbackController.setPlaybackMode(page.modeOptions[index].value))
                                page.noticeRequested(qsTr("无法更改播放模式。"), "danger")
                        }
                    }
                }
            }

            Timer {
                id: settingsVolumeCommit
                property real pendingValue: page.playbackController.volume
                interval: 40
                repeat: false
                onTriggered: page.playbackController.setVolume(pendingValue)
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 112
                color: Theme.surfacePrimary
                radius: Theme.radiusPanel
                border.width: 1
                border.color: Theme.borderSubtle

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.md
                    spacing: Theme.md

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: Theme.xs
                        Text { text: qsTr("关闭主窗口时"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong }
                        Text { Layout.fillWidth: true; text: qsTr("关闭到托盘会继续播放；普通最小化仍保留在任务栏。"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption; wrapMode: Text.Wrap }
                    }

                    AppComboBox {
                        id: closeBehaviorBox
                        objectName: "settingsCloseBehaviorBox"
                        Layout.preferredWidth: 240
                        model: page.closeBehaviorOptions
                        textRole: "label"
                        currentIndex: page.closeBehaviorIndex(page.desktopIntegrationController.closeBehavior)
                        accessibleName: qsTr("关闭主窗口时，当前为%1").arg(displayText)
                        onActivated: function(index) {
                            if (!page.desktopIntegrationController.setCloseBehavior(page.closeBehaviorOptions[index].value))
                                page.noticeRequested(qsTr("无法保存关闭行为。"), "danger")
                        }
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 92
                color: Theme.surfacePrimary
                radius: Theme.radiusPanel
                border.width: 1
                border.color: Theme.borderSubtle

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.md
                    spacing: Theme.md
                    Image { Layout.preferredWidth: Theme.iconMedium; Layout.preferredHeight: Theme.iconMedium; source: page.playbackController.audioDeviceAvailable ? Icons.volume : Icons.warning }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Text { text: qsTr("当前音频输出"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong }
                        Text {
                            id: audioDeviceText
                            Layout.fillWidth: true
                            text: page.playbackController.audioDeviceAvailable ? (page.playbackController.audioDeviceDescription || qsTr("系统默认音频设备")) : qsTr("当前没有可用的音频输出设备")
                            color: page.playbackController.audioDeviceAvailable ? Theme.textSecondary : Theme.danger
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.body
                            elide: Text.ElideRight
                            HoverHandler { id: audioDeviceHover }
                            AppToolTip {
                                parent: audioDeviceText
                                visible: audioDeviceHover.hovered && audioDeviceText.truncated
                                text: audioDeviceText.text
                            }
                        }
                        Text { text: qsTr("播放器会跟随系统默认音频设备的变化；当前设备仅供查看。" ); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                    }
                    StatusBadge { text: page.playbackController.audioDeviceAvailable ? qsTr("可用") : qsTr("无设备"); tone: page.playbackController.audioDeviceAvailable ? "success" : "danger" }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 92
                color: Theme.surfacePrimary
                radius: Theme.radiusPanel
                border.width: 1
                border.color: Theme.borderSubtle

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.md
                    spacing: Theme.md
                    ColumnLayout {
                        Layout.fillWidth: true
                        Text { text: qsTr("减少动画"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong }
                        Text { Layout.fillWidth: true; text: qsTr("当前值：%1。此选项目前仅供查看。").arg(Theme.reducedMotion ? qsTr("开启") : qsTr("关闭")); color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.body; wrapMode: Text.Wrap }
                    }
                    StatusBadge { text: qsTr("只读"); tone: "neutral" }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 160
                color: Theme.surfacePrimary
                radius: Theme.radiusPanel
                border.width: 1
                border.color: Theme.borderSubtle

                GridLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.md
                    columns: 2
                    columnSpacing: Theme.xl
                    rowSpacing: Theme.xs

                    Text { text: qsTr("关于 LoopNull Music"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong; Layout.columnSpan: 2 }
                    Text { text: qsTr("版本"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                    Text { text: page.applicationVersion; color: Theme.textSecondary; font.family: Theme.numericFontFamily; font.pixelSize: Theme.body }
                    Text { text: qsTr("运行模式"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                    Text { text: page.runtimeLabel(page.runtimeModeName); color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.body }
                    Text { text: qsTr("用户数据"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                    Text { text: page.dataLocationLabel; color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.body; elide: Text.ElideRight; Layout.fillWidth: true }
                }
            }

            Item { Layout.preferredHeight: Theme.sm }
        }
    }
}
