pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

FocusScope {
    id: drawer

    required property var playbackController
    required property var queueModel
    signal closeRequested
    signal noticeRequested(string message, string tone)

    property string draggedEntryId: ""
    property int dragSourceIndex: -1
    property int dropIndex: -1
    property string pendingRemoveEntryId: ""
    property string pendingRemoveTitle: ""

    Accessible.name: qsTr("播放队列面板，共 %1 首").arg(queueModel.count)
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

    function takeFocus() {
        if (queueModel.count > 0) {
            queueList.currentIndex = Math.max(0, Math.min(queueModel.currentIndex >= 0 ? queueModel.currentIndex : queueList.currentIndex, queueModel.count - 1))
            queueList.forceActiveFocus(Qt.TabFocusReason)
        } else {
            closeButton.forceActiveFocus(Qt.TabFocusReason)
        }
    }

    function removeEntry(entryId, title) {
        if (playbackController.removeQueueEntry(entryId))
            noticeRequested(qsTr("已从队列移除“%1”。").arg(title), "neutral")
        else
            noticeRequested(qsTr("无法移除这个队列项目。"), "danger")
    }

    function confirmKeyboardRemove(entryId, title) {
        pendingRemoveEntryId = entryId
        pendingRemoveTitle = title
        removeConfirm.open()
    }

    function finishDrag() {
        const entryId = draggedEntryId
        const target = dropIndex
        draggedEntryId = ""
        dragSourceIndex = -1
        dropIndex = -1
        if (entryId.length === 0 || target < 0)
            return
        if (playbackController.moveQueueEntry(entryId, target)) {
            queueList.currentIndex = target
            noticeRequested(qsTr("队列顺序已更新。"), "neutral")
        } else {
            noticeRequested(qsTr("无法移动这个队列项目，顺序未改变。"), "danger")
        }
    }

    Keys.onEscapePressed: function(event) {
        drawer.closeRequested()
        event.accepted = true
    }

    Rectangle {
        anchors.fill: parent
        color: Theme.surfacePrimary
        border.width: 1
        border.color: Theme.borderSubtle

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: Theme.sm
            spacing: Theme.xs

            RowLayout {
                Layout.fillWidth: true
                Layout.preferredHeight: Theme.minimumTarget

                Text {
                    Layout.fillWidth: true
                    text: qsTr("播放队列")
                    color: Theme.textPrimary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.sectionTitle
                    font.weight: Theme.weightStrong
                    Accessible.name: text
                    Accessible.role: Accessible.Heading
                }

                Text {
                    text: qsTr("%1 首").arg(drawer.queueModel.count)
                    color: Theme.textMuted
                    font.family: Theme.numericFontFamily
                    font.pixelSize: Theme.caption
                }

                IconButton {
                    id: clearButton
                    objectName: "queueClearButton"
                    iconSource: Icons.trash
                    danger: true
                    enabled: drawer.queueModel.count > 0
                    accessibleName: enabled ? qsTr("清空播放队列") : qsTr("播放队列已经为空")
                    onClicked: clearConfirm.open()
                    ToolTip.visible: hovered
                    ToolTip.text: accessibleName
                    ToolTip.delay: 500
                }

                IconButton {
                    id: closeButton
                    iconSource: Icons.close
                    accessibleName: qsTr("关闭播放队列")
                    onClicked: drawer.closeRequested()
                    ToolTip.visible: hovered
                    ToolTip.text: accessibleName
                    ToolTip.delay: 500
                }
            }

            Divider { Layout.fillWidth: true }

            ListView {
                id: queueList
                objectName: "formalQueueList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: drawer.queueModel.count > 0
                model: drawer.queueModel
                clip: true
                reuseItems: true
                cacheBuffer: Theme.listRowHeight * 4
                boundsBehavior: Flickable.StopAtBounds
                keyNavigationWraps: false
                focus: true
                Accessible.name: qsTr("播放队列项目")
                Accessible.role: Accessible.List

                delegate: ItemDelegate {
                    id: queueRow
                    required property int index
                    required property var model

                    width: queueList.width
                    height: Theme.listRowHeight
                    focusPolicy: Qt.StrongFocus
                    hoverEnabled: true
                    z: rowDrag.active ? 2 : 0
                    Accessible.name: (queueRow.model.title || qsTr("歌曲信息不可用")) + "，" + (queueRow.model.artist || qsTr("未知歌手")) + (queueRow.model.occurrenceCount > 1 ? qsTr("，第 %1 个重复项目，共 %2 个").arg(queueRow.model.occurrence).arg(queueRow.model.occurrenceCount) : "") + (queueRow.model.current ? qsTr("，当前播放项") : "") + (!queueRow.model.available ? qsTr("，不可用") : "")
                    Accessible.description: qsTr("Enter 播放，Delete 请求移除，Alt+Up 或 Alt+Down 调整顺序")
                    Accessible.role: Accessible.ListItem
                    Accessible.selected: queueList.currentIndex === index

                    background: Rectangle {
                        color: queueRow.down ? Theme.surfacePressed : queueRow.model.current || queueList.currentIndex === queueRow.index ? Theme.surfaceSelected : queueRow.hovered ? Theme.surfaceHover : "transparent"
                        radius: Theme.radiusSmall
                        border.width: queueRow.model.current ? 1 : 0
                        border.color: Theme.accent
                        FocusRing { anchors.fill: parent; active: queueRow.activeFocus || (queueList.activeFocus && queueList.currentIndex === queueRow.index) }

                        Rectangle {
                            anchors.left: parent.left
                            anchors.verticalCenter: parent.verticalCenter
                            width: 3
                            height: 32
                            radius: width / 2
                            color: Theme.accent
                            visible: Boolean(queueRow.model.current)
                        }

                        Rectangle {
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: drawer.dragSourceIndex < drawer.dropIndex ? undefined : parent.top
                            anchors.bottom: drawer.dragSourceIndex < drawer.dropIndex ? parent.bottom : undefined
                            height: 2
                            color: Theme.focusRing
                            visible: drawer.draggedEntryId.length > 0 && drawer.dropIndex === queueRow.index
                        }
                    }

                    contentItem: RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: Theme.xxs
                        anchors.rightMargin: Theme.xxs
                        spacing: Theme.xs

                        Item {
                            id: dragHandle
                            Layout.preferredWidth: Theme.minimumTarget
                            Layout.preferredHeight: Theme.minimumTarget
                            Accessible.name: qsTr("拖动 %1 调整队列顺序").arg(queueRow.model.title || qsTr("歌曲"))
                            Accessible.role: Accessible.Grip

                            Image {
                                anchors.centerIn: parent
                                width: Theme.iconMedium
                                height: Theme.iconMedium
                                source: Icons.drag
                                opacity: queueRow.model.movable ? 1 : 0.35
                            }

                            DragHandler {
                                id: rowDrag
                                enabled: Boolean(queueRow.model.movable)
                                target: queueRow
                                xAxis.enabled: false
                                onActiveChanged: {
                                    if (active) {
                                        drawer.draggedEntryId = String(queueRow.model.entryId)
                                        drawer.dragSourceIndex = queueRow.index
                                        drawer.dropIndex = queueRow.index
                                    } else if (drawer.draggedEntryId === String(queueRow.model.entryId)) {
                                        // ListView owns the delegate position. Reset the
                                        // transient drag offset before asking the service
                                        // to move, so a rejected move visibly rolls back.
                                        queueRow.x = 0
                                        queueRow.y = queueRow.index * Theme.listRowHeight
                                        Qt.callLater(drawer.finishDrag)
                                    }
                                }
                            }
                        }

                        CoverPlaceholder {
                            Layout.preferredWidth: Theme.coverRow
                            Layout.preferredHeight: Theme.coverRow
                            source: queueRow.model.artworkUrl || ""
                            accessibleName: qsTr("队列歌曲封面")
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 0
                            Text {
                                Layout.fillWidth: true
                                text: queueRow.model.title || qsTr("歌曲信息不可用")
                                color: queueRow.model.available ? Theme.textPrimary : Theme.textMuted
                                font.family: Theme.fontFamily
                                font.pixelSize: Theme.body
                                font.weight: queueRow.model.current ? Theme.weightStrong : Theme.weightRegular
                                elide: Text.ElideRight
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: Theme.xxs
                                Text {
                                    Layout.fillWidth: true
                                    text: queueRow.model.artist || qsTr("未知歌手")
                                    color: Theme.textMuted
                                    font.family: Theme.fontFamily
                                    font.pixelSize: Theme.caption
                                    elide: Text.ElideRight
                                }
                                StatusBadge {
                                    visible: !queueRow.model.available || queueRow.model.occurrenceCount > 1
                                    text: !queueRow.model.available ? qsTr("不可用") : qsTr("重复 %1/%2").arg(queueRow.model.occurrence).arg(queueRow.model.occurrenceCount)
                                    tone: !queueRow.model.available ? "danger" : "neutral"
                                }
                            }
                        }

                        Text {
                            text: drawer.formatTime(Number(queueRow.model.duration || 0))
                            color: Theme.textMuted
                            font.family: Theme.numericFontFamily
                            font.pixelSize: Theme.caption
                        }

                        IconButton {
                            iconSource: Icons.trash
                            danger: true
                            enabled: Boolean(queueRow.model.removable)
                            accessibleName: qsTr("从队列移除 %1").arg(queueRow.model.title || qsTr("歌曲"))
                            onClicked: drawer.removeEntry(String(queueRow.model.entryId), queueRow.model.title || qsTr("歌曲"))
                            ToolTip.visible: hovered
                            ToolTip.text: accessibleName
                            ToolTip.delay: 500
                        }
                    }

                    Drag.active: rowDrag.active
                    Drag.source: queueRow
                    Drag.hotSpot.x: width / 2
                    Drag.hotSpot.y: height / 2

                    DropArea {
                        anchors.fill: parent
                        enabled: drawer.draggedEntryId.length > 0 && drawer.draggedEntryId !== String(queueRow.model.entryId)
                        onEntered: drawer.dropIndex = queueRow.index
                        onPositionChanged: function(drag) {
                            drawer.dropIndex = queueRow.index
                        }
                    }

                    onClicked: {
                        queueList.currentIndex = index
                        if (!drawer.playbackController.playQueueEntry(String(queueRow.model.entryId)) && !drawer.playbackController.hasError)
                            drawer.noticeRequested(qsTr("无法播放这个队列项目。"), "danger")
                    }
                }

                Keys.onPressed: function(event) {
                    if (event.key === Qt.Key_Up && (event.modifiers & Qt.AltModifier)) {
                        if (currentIndex > 0) {
                            const entryId = drawer.queueModel.entryIdAt(currentIndex)
                            if (drawer.playbackController.moveQueueEntry(entryId, currentIndex - 1))
                                currentIndex -= 1
                            else
                                drawer.noticeRequested(qsTr("无法向上移动这个队列项目。"), "danger")
                        }
                        event.accepted = true
                    } else if (event.key === Qt.Key_Down && (event.modifiers & Qt.AltModifier)) {
                        if (currentIndex >= 0 && currentIndex < count - 1) {
                            const entryId = drawer.queueModel.entryIdAt(currentIndex)
                            if (drawer.playbackController.moveQueueEntry(entryId, currentIndex + 1))
                                currentIndex += 1
                            else
                                drawer.noticeRequested(qsTr("无法向下移动这个队列项目。"), "danger")
                        }
                        event.accepted = true
                    } else if (event.key === Qt.Key_Up) {
                        currentIndex = Math.max(0, currentIndex - 1)
                        positionViewAtIndex(currentIndex, ListView.Contain)
                        event.accepted = true
                    } else if (event.key === Qt.Key_Down) {
                        currentIndex = Math.min(count - 1, currentIndex + 1)
                        positionViewAtIndex(currentIndex, ListView.Contain)
                        event.accepted = true
                    } else if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter) && currentIndex >= 0) {
                        drawer.playbackController.playQueueEntry(drawer.queueModel.entryIdAt(currentIndex))
                        event.accepted = true
                    } else if (event.key === Qt.Key_Delete && currentIndex >= 0) {
                        drawer.confirmKeyboardRemove(drawer.queueModel.entryIdAt(currentIndex), drawer.queueModel.titleAt(currentIndex) || qsTr("歌曲"))
                        event.accepted = true
                    }
                }

                ScrollIndicator.vertical: ScrollIndicator { }
            }

            EmptyState {
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: drawer.queueModel.count === 0
                title: qsTr("播放队列为空")
                description: qsTr("可从歌曲操作菜单选择“下一首播放”或“添加到队列末尾”。")
                actionText: qsTr("关闭队列")
                onActionTriggered: drawer.closeRequested()
            }

            Text {
                Layout.fillWidth: true
                text: qsTr("Enter 播放 · Delete 确认移除 · Alt+↑/↓ 重排")
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.caption
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
            }
        }
    }

    AppDialog {
        id: clearConfirm
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        title: qsTr("清空播放队列？")
        message: qsTr("这会移除播放队列中的全部项目；不会删除歌曲、收藏或曲库记录。若当前播放来自队列，将按既有队列契约停止并清除当前媒体。")
        acceptText: qsTr("清空队列")
        rejectText: qsTr("取消")
        onAccepted: {
            if (drawer.playbackController.clearQueue())
                drawer.noticeRequested(qsTr("播放队列已清空。"), "neutral")
        }
        onClosed: Qt.callLater(drawer.takeFocus)
    }

    AppDialog {
        id: removeConfirm
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        title: qsTr("从队列移除这个项目？")
        message: qsTr("将只移除队列中的这一次“%1”，其他重复项目不会变化。").arg(drawer.pendingRemoveTitle || qsTr("歌曲"))
        acceptText: qsTr("移除")
        rejectText: qsTr("取消")
        onAccepted: drawer.removeEntry(drawer.pendingRemoveEntryId, drawer.pendingRemoveTitle || qsTr("歌曲"))
        onClosed: Qt.callLater(drawer.takeFocus)
    }
}
