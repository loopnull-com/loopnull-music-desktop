pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

FocusScope {
    id: view

    required property var songsModel
    required property var playbackController
    required property var favoriteStatus
    required property var favoriteActions
    property bool queryActive: false
    property bool favoritesAreTrue: false
    property string detailRoleName: ""
    property var detailFormatter: function(unusedValue, unusedModel) { return "" }
    property string emptyTitle: qsTr("这里暂时没有歌曲")
    property string emptyDescription: qsTr("歌曲可用后会显示在这里。")
    property string searchEmptyTitle: qsTr("没有找到匹配的歌曲")
    property string searchEmptyDescription: qsTr("尝试修改搜索关键词或筛选条件")
    property int selectedIndex: -1
    property bool firstRevealPending: true
    signal noticeRequested(string message, string tone)

    readonly property int loadedCount: songsModel ? songsModel.count : 0
    readonly property int totalCount: songsModel ? songsModel.totalCount : 0
    readonly property bool hasMore: songsModel ? songsModel.hasMore : false

    function sourceName(value) {
        if (value === "user")
            return qsTr("我的曲库")
        if (value === "temporary")
            return qsTr("临时歌曲")
        return qsTr("未知来源")
    }

    function formatDuration(milliseconds) {
        if (!Number.isFinite(milliseconds) || milliseconds <= 0)
            return "0:00"
        const seconds = Math.floor(milliseconds / 1000)
        const hours = Math.floor(seconds / 3600)
        const minutes = Math.floor((seconds % 3600) / 60)
        const remainder = seconds % 60
        if (hours > 0)
            return hours + ":" + (minutes < 10 ? "0" : "") + minutes + ":" + (remainder < 10 ? "0" : "") + remainder
        return minutes + ":" + (remainder < 10 ? "0" : "") + remainder
    }

    function takeFocus() {
        songView.forceActiveFocus(Qt.TabFocusReason)
    }

    function clearSelection() {
        selectedIndex = -1
    }

    Connections {
        target: view.songsModel
        ignoreUnknownSignals: true

        function onModelReset() {
            view.clearSelection()
        }
    }

    onVisibleChanged: {
        if (visible && firstRevealPending)
            firstRevealTimer.restart()
    }

    Timer {
        id: firstRevealTimer
        interval: 120
        repeat: false
        onTriggered: {
            if (view.visible && view.firstRevealPending) {
                songView.positionViewAtBeginning()
                view.firstRevealPending = false
            }
        }
    }

    Component.onCompleted: {
        if (visible && firstRevealPending)
            firstRevealTimer.restart()
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.xs

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 28
            spacing: Theme.sm

            Text {
                Layout.fillWidth: true
                text: qsTr("已加载 %1 首，共 %2 首").arg(view.loadedCount).arg(view.totalCount)
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.caption
            }

            StatusBadge {
                visible: view.selectedIndex >= 0
                text: qsTr("已选择 1 首")
                tone: "accent"
            }

            SecondaryButton {
                visible: view.selectedIndex >= 0
                text: qsTr("清除选择")
                accessibleName: qsTr("清除歌曲选择")
                onClicked: view.clearSelection()
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 30
            visible: view.loadedCount > 0
            color: Theme.surfaceSecondary
            radius: Theme.radiusSmall

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: Theme.sm + 18 + Theme.sm + Theme.coverRow + Theme.sm
                anchors.rightMargin: Theme.xs
                spacing: Theme.sm

                Text {
                    Layout.fillWidth: true
                    text: qsTr("歌曲")
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                }

                Text {
                    Layout.preferredWidth: Math.min(180, Math.max(110, view.width * 0.16))
                    visible: view.width >= 760
                    text: qsTr("歌手")
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                }

                Text {
                    Layout.preferredWidth: Math.min(170, Math.max(100, view.width * 0.14))
                    visible: view.width >= 900
                    text: qsTr("专辑")
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                }

                Text {
                    Layout.preferredWidth: 72
                    visible: view.width >= 1040
                    text: qsTr("来源")
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                }

                Text {
                    Layout.preferredWidth: view.detailRoleName.length > 0 && view.width >= 900 ? Math.min(170, Math.max(96, view.width * 0.14)) : 0
                    visible: width > 0
                    text: qsTr("状态 / 记录")
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                    horizontalAlignment: Text.AlignRight
                }

                Text {
                    Layout.preferredWidth: 42
                    text: qsTr("时长")
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                    horizontalAlignment: Text.AlignRight
                }
            }
        }

        ListView {
            id: songView
            objectName: "formalSongList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: view.loadedCount > 0
            clip: true
            model: view.songsModel
            boundsBehavior: Flickable.StopAtBounds
            keyNavigationWraps: false
            currentIndex: 0
            reuseItems: true
            cacheBuffer: Theme.listRowHeight * 3
            focus: true
            Accessible.name: qsTr("歌曲列表，共 %1 首结果").arg(view.totalCount)
            Accessible.role: Accessible.List

            delegate: SongListRow {
                id: songRow
                objectName: "formalSongRow"
                required property int index
                required property var model

                width: songView.width
                title: model.title && model.title.length > 0 ? model.title : qsTr("歌曲信息不可用")
                artist: model.artist && model.artist.length > 0 ? model.artist : qsTr("未知歌手")
                album: model.album && model.album.length > 0 ? model.album : qsTr("未知专辑")
                durationText: view.formatDuration(Number(model.duration || 0))
                sourceLabel: view.sourceName(String(model.source || ""))
                coverSource: model.artworkUrl || ""
                unavailable: !Boolean(model.available)
                playing: view.playbackController.hasCurrentItem && view.playbackController.currentItemId === String(model.trackKey)
                selected: view.selectedIndex === index
                favorite: {
                    if (view.favoritesAreTrue)
                        return true
                    view.favoriteStatus.revision
                    return view.favoriteStatus.isFavorite(String(model.trackKey))
                }
                detailLabel: view.detailRoleName.length > 0 ? view.detailFormatter(model[view.detailRoleName], model) : ""
                showFavoriteAction: true
                favoriteActionEnabled: view.favoriteActions.canFavorite(String(model.trackKey))
                showPlayAction: true
                playActionEnabled: Boolean(model.available)
                showMoreAction: true
                moreActionEnabled: true

                onClicked: {
                    view.selectedIndex = index
                    songView.currentIndex = index
                    songView.forceActiveFocus(Qt.MouseFocusReason)
                }
                onPlayRequested: view.playbackController.playTrack(String(model.trackKey))
                onFavoriteRequested: view.favoriteActions.toggleFavorite(String(model.trackKey))
                onMoreRequested: rowActionMenu.popupFor(songRow)

                TrackActionMenu {
                    id: rowActionMenu
                    objectName: "formalTrackActionMenu"
                    parent: Overlay.overlay
                    playbackController: view.playbackController
                    favoriteActions: view.favoriteActions
                    trackKey: String(songRow.model.trackKey)
                    trackTitle: songRow.title
                    available: Boolean(songRow.model.available)
                    favorite: songRow.favorite
                    onNoticeRequested: function(message, tone) {
                        view.noticeRequested(message, tone)
                    }
                }
            }

            Keys.onSpacePressed: function(event) {
                if (currentIndex >= 0) {
                    if (view.selectedIndex === currentIndex)
                        view.clearSelection()
                    else
                        view.selectedIndex = currentIndex
                    event.accepted = true
                }
            }
            Keys.onReturnPressed: function(event) {
                if (currentIndex >= 0) {
                    view.selectedIndex = currentIndex
                    event.accepted = true
                }
            }
            Keys.onPressed: function(event) {
                if (event.key === Qt.Key_Home && count > 0) {
                    currentIndex = 0
                    positionViewAtBeginning()
                    event.accepted = true
                } else if (event.key === Qt.Key_End && count > 0) {
                    currentIndex = count - 1
                    positionViewAtEnd()
                    event.accepted = true
                } else if (event.key === Qt.Key_PageUp) {
                    contentY = Math.max(originY, contentY - height)
                    event.accepted = true
                } else if (event.key === Qt.Key_PageDown) {
                    contentY = Math.max(
                        originY,
                        Math.min(originY + contentHeight - height, contentY + height)
                    )
                    event.accepted = true
                }
            }
            Keys.onEscapePressed: function(event) {
                if (view.selectedIndex >= 0) {
                    view.clearSelection()
                    event.accepted = true
                }
            }

            ScrollIndicator.vertical: ScrollIndicator { }
        }

        LoadingState {
            Layout.alignment: Qt.AlignHCenter | Qt.AlignVCenter
            visible: view.songsModel.loading && view.loadedCount === 0
            label: qsTr("正在加载真实曲库")
        }

        ErrorState {
            Layout.alignment: Qt.AlignHCenter | Qt.AlignVCenter
            Layout.maximumWidth: 520
            visible: view.songsModel.error && view.loadedCount === 0
            title: qsTr("无法加载歌曲")
            description: view.songsModel.errorMessage.length > 0 ? view.songsModel.errorMessage : qsTr("曲库暂时无法读取，请重试。")
            actionText: qsTr("重试")
            onActionTriggered: view.songsModel.refresh()
        }

        EmptyState {
            Layout.alignment: Qt.AlignHCenter | Qt.AlignVCenter
            Layout.maximumWidth: 520
            visible: !view.songsModel.loading && !view.songsModel.error && view.loadedCount === 0
            title: view.queryActive ? view.searchEmptyTitle : view.emptyTitle
            description: view.queryActive ? view.searchEmptyDescription : view.emptyDescription
            actionText: view.queryActive ? qsTr("清除选择条件") : qsTr("刷新")
            onActionTriggered: {
                if (view.queryActive && view.songsModel.clearQuery)
                    view.songsModel.clearQuery()
                else
                    view.songsModel.refresh()
            }
        }

        RowLayout {
            Layout.fillWidth: true
            visible: view.loadedCount > 0

            Text {
                Layout.fillWidth: true
                text: view.hasMore ? qsTr("还有更多结果") : qsTr("已显示全部结果")
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.caption
            }

            LoadingState {
                visible: view.songsModel.loading && view.loadedCount > 0
                running: visible
                label: qsTr("正在加载更多")
            }

            SecondaryButton {
                visible: view.hasMore && !view.songsModel.loading
                text: qsTr("加载更多")
                accessibleName: qsTr("加载下一页歌曲")
                onClicked: view.songsModel.loadMore()
            }

            SecondaryButton {
                visible: view.songsModel.error && view.loadedCount > 0
                text: qsTr("重试加载")
                accessibleName: qsTr("重试加载更多歌曲")
                onClicked: view.songsModel.loadMore()
            }
        }
    }
}
