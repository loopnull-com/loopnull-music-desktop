pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

Rectangle {
    id: player

    required property var playbackController
    required property var favoriteStatus
    required property var favoriteActions
    property bool compact: false
    property bool queueOpen: false
    signal queueRequested(var opener)
    signal noticeRequested(string message, string tone)

    readonly property bool hasMedia: playbackController.hasCurrentItem
    readonly property string trackKey: hasMedia ? playbackController.currentItemId : ""
    readonly property bool favoriteAllowed: hasMedia && favoriteActions.canFavorite(trackKey)
    readonly property bool currentFavorite: {
        favoriteStatus.revision
        return favoriteAllowed && favoriteStatus.isFavorite(trackKey)
    }
    readonly property string displayTitle: hasMedia && playbackController.currentTitle.length > 0 ? playbackController.currentTitle : hasMedia ? qsTr("曲目信息不可用") : qsTr("尚未选择歌曲")
    readonly property string displayArtist: hasMedia && playbackController.currentArtist.length > 0 ? playbackController.currentArtist : hasMedia ? qsTr("未知歌手") : qsTr("从本地曲库选择歌曲")
    readonly property url artworkSource: hasMedia ? playbackController.currentArtworkUrl : ""
    readonly property bool busy: ["loading", "stalled", "buffering"].indexOf(playbackController.mediaStatus) >= 0

    color: Theme.surfacePrimary
    border.width: 1
    border.color: Theme.borderSubtle
    Accessible.name: hasMedia ? qsTr("当前歌曲：%1，%2，%3").arg(displayTitle).arg(displayArtist).arg(stateLabel()) : qsTr("播放器：尚未选择歌曲")
    Accessible.role: Accessible.Pane

    function formatTime(milliseconds) {
        if (!Number.isFinite(milliseconds) || milliseconds <= 0)
            return "0:00"
        const totalSeconds = Math.floor(milliseconds / 1000)
        const hours = Math.floor(totalSeconds / 3600)
        const minutes = Math.floor((totalSeconds % 3600) / 60)
        const seconds = totalSeconds % 60
        if (hours > 0)
            return hours + ":" + (minutes < 10 ? "0" : "") + minutes + ":" + (seconds < 10 ? "0" : "") + seconds
        return minutes + ":" + (seconds < 10 ? "0" : "") + seconds
    }

    function stateLabel() {
        if (playbackController.hasError)
            return playbackController.errorMessage
        if (!hasMedia)
            return qsTr("尚未加载")
        if (playbackController.mediaStatus === "loading")
            return qsTr("正在加载")
        if (playbackController.mediaStatus === "stalled")
            return qsTr("播放暂时停滞")
        if (playbackController.mediaStatus === "buffering")
            return qsTr("正在缓冲")
        if (playbackController.mediaStatus === "invalid")
            return qsTr("媒体不可用")
        if (playbackController.isPlaying)
            return qsTr("正在播放")
        if (playbackController.isPaused)
            return qsTr("已暂停")
        if (playbackController.mediaStatus === "loaded" || playbackController.mediaStatus === "buffered")
            return qsTr("已加载")
        return qsTr("已停止")
    }

    function modeLabel(value) {
        if (value === "shuffle")
            return qsTr("随机播放")
        if (value === "repeat_one")
            return qsTr("单曲循环")
        return qsTr("顺序播放（按当前队列顺序）")
    }

    function modeIcon(value) {
        if (value === "shuffle")
            return Icons.shuffle
        if (value === "repeat_one")
            return Icons.repeat
        return Icons.queue
    }

    function submitSeek(value) {
        const duration = Math.max(0, playbackController.duration)
        const target = Math.max(0, Math.min(Math.round(value), duration))
        if (!playbackController.seek(target))
            noticeRequested(qsTr("无法调整当前歌曲的播放位置。"), "danger")
    }

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: player.compact ? Theme.sm : Theme.md
        anchors.rightMargin: player.compact ? Theme.sm : Theme.md
        anchors.topMargin: Theme.xs
        anchors.bottomMargin: Theme.xs
        spacing: player.compact ? Theme.xs : Theme.md

        RowLayout {
            Layout.preferredWidth: player.compact ? 232 : 312
            Layout.minimumWidth: player.compact ? 196 : 240
            spacing: Theme.sm

            CoverPlaceholder {
                Layout.preferredWidth: player.compact ? 52 : 64
                Layout.preferredHeight: width
                source: player.artworkSource
                accessibleName: player.hasMedia ? qsTr("%1 的封面").arg(player.displayTitle) : qsTr("歌曲封面占位")
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0

                Text {
                    Layout.fillWidth: true
                    text: player.displayTitle
                    color: Theme.textPrimary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.body
                    font.weight: Theme.weightStrong
                    elide: Text.ElideRight
                }

                Text {
                    Layout.fillWidth: true
                    text: player.displayArtist
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.metadata
                    elide: Text.ElideRight
                }

                Text {
                    Layout.fillWidth: true
                    text: player.stateLabel()
                    color: player.playbackController.hasError ? Theme.danger : player.busy ? Theme.warning : Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                    elide: Text.ElideRight
                }
            }

            IconButton {
                iconSource: player.currentFavorite ? Icons.heartFilled : Icons.heart
                accessibleName: !player.hasMedia ? qsTr("没有可收藏的当前歌曲") : !player.favoriteAllowed ? qsTr("临时歌曲不能加入长期收藏") : player.currentFavorite ? qsTr("取消收藏当前歌曲") : qsTr("收藏当前歌曲")
                selected: player.currentFavorite
                enabled: player.favoriteAllowed
                onClicked: player.favoriteActions.toggleFavorite(player.trackKey)
                ToolTip.visible: hovered
                ToolTip.text: accessibleName
                ToolTip.delay: 500
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: player.compact ? 292 : 340
            Layout.maximumWidth: 720
            spacing: 0

            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: Theme.xs

                IconButton {
                    objectName: "playerPreviousButton"
                    iconSource: Icons.previous
                    accessibleName: enabled ? qsTr("上一首，Ctrl+Left") : qsTr("当前没有可播放的上一首")
                    enabled: player.playbackController.canGoPrevious
                    onClicked: player.playbackController.previous()
                    ToolTip.visible: hovered
                    ToolTip.text: accessibleName
                    ToolTip.delay: 500
                }

                IconButton {
                    id: playButton
                    objectName: "playerPlayPauseButton"
                    implicitWidth: Theme.minimumTarget
                    implicitHeight: Theme.minimumTarget
                    iconSource: player.playbackController.isPlaying ? Icons.pauseDark : Icons.playDark
                    iconSize: Theme.iconLarge
                    accessibleName: !enabled ? qsTr("尚未选择可播放媒体") : player.playbackController.isPlaying ? qsTr("暂停，Ctrl+Space") : qsTr("播放，Ctrl+Space")
                    enabled: player.hasMedia
                    onClicked: player.playbackController.togglePlayPause()
                    background: Rectangle {
                        color: playButton.enabled ? playButton.down ? Theme.accentPressed : playButton.hovered ? Theme.accentHover : Theme.accent : Theme.textDisabled
                        radius: width / 2
                        FocusRing { anchors.fill: parent; active: playButton.activeFocus }
                    }
                    ToolTip.visible: hovered
                    ToolTip.text: accessibleName
                    ToolTip.delay: 500
                }

                IconButton {
                    objectName: "playerNextButton"
                    iconSource: Icons.next
                    accessibleName: enabled ? qsTr("下一首，Ctrl+Right") : qsTr("当前没有可播放的下一首")
                    enabled: player.playbackController.canGoNext
                    onClicked: player.playbackController.next()
                    ToolTip.visible: hovered
                    ToolTip.text: accessibleName
                    ToolTip.delay: 500
                }

                IconButton {
                    id: modeButton
                    objectName: "playerModeButton"
                    iconSource: player.modeIcon(player.playbackController.playbackMode)
                    selected: player.playbackController.playbackMode !== "sequential"
                    accessibleName: qsTr("播放模式：%1").arg(player.modeLabel(player.playbackController.playbackMode))
                    onClicked: modeMenu.open()
                    ToolTip.visible: hovered
                    ToolTip.text: accessibleName
                    ToolTip.delay: 500

                    Menu {
                        id: modeMenu
                        objectName: "playerModeMenu"
                        parent: modeButton
                        y: -implicitHeight
                        width: 276
                        padding: Theme.xxs
                        background: Rectangle {
                            color: Theme.surfaceElevated
                            radius: Theme.radiusControl
                            border.width: 1
                            border.color: Theme.borderStrong
                        }
                        AppMenuItem {
                            text: qsTr("顺序播放（按当前队列顺序）")
                            iconSource: player.playbackController.playbackMode === "sequential" ? Icons.check : Icons.queue
                            accessibleName: text + (player.playbackController.playbackMode === "sequential" ? qsTr("，当前已选择") : "")
                            onTriggered: player.playbackController.setPlaybackMode("sequential")
                        }
                        AppMenuItem {
                            text: qsTr("随机播放")
                            iconSource: player.playbackController.playbackMode === "shuffle" ? Icons.check : Icons.shuffle
                            accessibleName: text + (player.playbackController.playbackMode === "shuffle" ? qsTr("，当前已选择") : "")
                            onTriggered: player.playbackController.setPlaybackMode("shuffle")
                        }
                        AppMenuItem {
                            text: qsTr("单曲循环")
                            iconSource: player.playbackController.playbackMode === "repeat_one" ? Icons.check : Icons.repeat
                            accessibleName: text + (player.playbackController.playbackMode === "repeat_one" ? qsTr("，当前已选择") : "")
                            onTriggered: player.playbackController.setPlaybackMode("repeat_one")
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: Theme.xs

                Text {
                    text: player.formatTime(seekSlider.pressed ? seekSlider.value : player.playbackController.position)
                    color: Theme.textMuted
                    font.family: Theme.numericFontFamily
                    font.pixelSize: Theme.caption
                    Layout.preferredWidth: player.playbackController.duration >= 3600000 ? 52 : 38
                    horizontalAlignment: Text.AlignRight
                }

                BaseSlider {
                    id: seekSlider
                    objectName: "playerSeekSlider"
                    Layout.fillWidth: true
                    from: 0
                    to: Math.max(0, player.playbackController.duration)
                    stepSize: 1000
                    enabled: player.hasMedia && player.playbackController.seekable && player.playbackController.duration > 0
                    accessibleName: enabled ? qsTr("播放进度：%1，共 %2").arg(player.formatTime(value)).arg(player.formatTime(to)) : qsTr("当前媒体不可调整播放位置")
                    property bool commitPending: false

                    Binding on value {
                        value: Math.max(0, Math.min(player.playbackController.position, seekSlider.to))
                        when: !seekSlider.pressed
                        restoreMode: Binding.RestoreBindingOrValue
                    }

                    onPressedChanged: {
                        if (pressed) {
                            commitPending = true
                        } else if (commitPending) {
                            commitPending = false
                            player.submitSeek(value)
                        }
                    }
                    onMoved: {
                        // Keyboard adjustments do not enter the pressed state.
                        // Mouse/touch dragging is committed once on release.
                        if (!pressed)
                            player.submitSeek(value)
                    }
                }

                Text {
                    text: player.formatTime(player.playbackController.duration)
                    color: Theme.textMuted
                    font.family: Theme.numericFontFamily
                    font.pixelSize: Theme.caption
                    Layout.preferredWidth: player.playbackController.duration >= 3600000 ? 52 : 38
                }
            }
        }

        RowLayout {
            Layout.preferredWidth: player.compact ? Theme.iconButtonSize * 2 + Theme.xs : 224
            Layout.minimumWidth: player.compact ? Theme.iconButtonSize * 2 + Theme.xs : 168
            spacing: Theme.xs

            IconButton {
                id: volumeButton
                objectName: "playerVolumeButton"
                iconSource: player.playbackController.muted || player.playbackController.volume <= 0 ? Icons.volumeOff : Icons.volume
                accessibleName: player.compact ? qsTr("打开音量和静音控制，当前 %1%").arg(Math.round(player.playbackController.volume * 100)) : player.playbackController.muted ? qsTr("取消静音，Ctrl+M") : qsTr("静音，Ctrl+M")
                selected: player.playbackController.muted
                onClicked: {
                    if (player.compact)
                        volumePopup.open()
                    else
                        player.playbackController.setMuted(!player.playbackController.muted)
                }
                ToolTip.visible: hovered
                ToolTip.text: accessibleName
                ToolTip.delay: 500

                Popup {
                    id: volumePopup
                    parent: volumeButton
                    x: Math.round((volumeButton.width - width) / 2)
                    y: -height - Theme.xs
                    width: 220
                    height: 68
                    padding: Theme.sm
                    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
                    background: Rectangle {
                        color: Theme.surfaceElevated
                        radius: Theme.radiusControl
                        border.width: 1
                        border.color: Theme.borderStrong
                    }
                    contentItem: RowLayout {
                        IconButton {
                            iconSource: player.playbackController.muted ? Icons.volumeOff : Icons.volume
                            selected: player.playbackController.muted
                            accessibleName: player.playbackController.muted ? qsTr("取消静音") : qsTr("静音")
                            onClicked: player.playbackController.setMuted(!player.playbackController.muted)
                        }
                        BaseSlider {
                            Layout.fillWidth: true
                            from: 0
                            to: 1
                            stepSize: 0.01
                            value: player.playbackController.volume
                            accessibleName: qsTr("音量 %1%").arg(Math.round(value * 100))
                            onMoved: player.playbackController.setVolume(value)
                        }
                    }
                }
            }

            BaseSlider {
                id: volumeSlider
                objectName: "playerVolumeSlider"
                Layout.fillWidth: true
                visible: !player.compact
                from: 0
                to: 1
                stepSize: 0.01
                accessibleName: qsTr("音量：%1%").arg(Math.round(value * 100))
                Binding on value {
                    value: player.playbackController.volume
                    when: !volumeSlider.pressed
                    restoreMode: Binding.RestoreBindingOrValue
                }
                onMoved: {
                    volumeCommit.pendingValue = value
                    if (!volumeCommit.running)
                        volumeCommit.start()
                }
                onPressedChanged: {
                    if (!pressed) {
                        volumeCommit.stop()
                        player.playbackController.setVolume(value)
                    }
                }
            }

            Timer {
                id: volumeCommit
                property real pendingValue: player.playbackController.volume
                interval: 40
                repeat: false
                onTriggered: player.playbackController.setVolume(pendingValue)
            }

            IconButton {
                id: queueButton
                objectName: "playerQueueButton"
                iconSource: Icons.queue
                accessibleName: player.queueOpen ? qsTr("关闭播放队列，共 %1 首").arg(player.playbackController.queueCount) : qsTr("打开播放队列，共 %1 首").arg(player.playbackController.queueCount)
                selected: player.queueOpen
                onClicked: player.queueRequested(queueButton)
                ToolTip.visible: hovered
                ToolTip.text: accessibleName
                ToolTip.delay: 500
            }
        }
    }

    Connections {
        target: player.playbackController
        function onCurrentItemChanged() {
            seekSlider.commitPending = false
        }
    }
}
