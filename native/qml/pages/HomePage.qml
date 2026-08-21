pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

PageFrame {
    id: page

    required property var playbackController
    required property var librarySummary
    required property var favoriteSongsModel
    required property var recentSongsModel
    required property var favoriteStatus
    required property var favoriteActions
    readonly property bool supportsSearch: false
    readonly property string searchText: ""
    signal navigationRequested(string pageKey)
    signal noticeRequested(string message, string tone)

    pageTitle: qsTr("首页")
    purpose: qsTr("首页只汇总用户曲库、临时媒体、收藏和最近播放；不会自动播放或修改统计。")

    function applySearchText(unusedText) { }
    function clearSearch() { }
    function clearSelection() { }
    function takeFocus() { homeFlick.forceActiveFocus(Qt.TabFocusReason) }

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

    function sourceName(value) {
        if (value === "user") return qsTr("我的曲库")
        if (value === "temporary") return qsTr("临时歌曲")
        return qsTr("未知来源")
    }

    Flickable {
        id: homeFlick
        anchors.fill: parent
        contentWidth: width
        contentHeight: homeContent.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        focus: true
        Accessible.name: qsTr("首页真实数据摘要")
        Accessible.role: Accessible.Pane
        ScrollIndicator.vertical: ScrollIndicator { }

        ColumnLayout {
            id: homeContent
            width: homeFlick.width
            spacing: Theme.md

            GridLayout {
                Layout.fillWidth: true
                columns: 4
                columnSpacing: Theme.sm
                rowSpacing: Theme.sm

                Repeater {
                    model: [
                        { "label": qsTr("全部歌曲"), "value": page.librarySummary.allSongCount },
                        { "label": qsTr("我的曲库"), "value": page.librarySummary.userSongCount },
                        { "label": qsTr("临时歌曲"), "value": page.librarySummary.temporarySongCount },
                        { "label": qsTr("收藏"), "value": page.librarySummary.favoriteCount }
                    ]

                    delegate: Rectangle {
                        id: metric
                        required property var modelData
                        Layout.fillWidth: true
                        Layout.preferredHeight: 84
                        color: Theme.surfacePrimary
                        radius: Theme.radiusPanel
                        border.width: 1
                        border.color: Theme.borderSubtle
                        Accessible.name: modelData.label + "，" + modelData.value
                        Accessible.role: Accessible.StaticText

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: Theme.sm
                            spacing: Theme.xxs
                            Text { text: metric.modelData.value; color: Theme.textPrimary; font.family: Theme.numericFontFamily; font.pixelSize: Theme.pageTitle; font.weight: Theme.weightDisplay }
                            Text { text: metric.modelData.label; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                        }
                    }
                }
            }

            ErrorState {
                Layout.alignment: Qt.AlignHCenter
                Layout.maximumWidth: 520
                visible: page.librarySummary.error
                title: qsTr("曲库概况暂时不可用")
                description: page.librarySummary.errorMessage
                actionText: qsTr("重试")
                onActionTriggered: page.librarySummary.refresh()
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 116
                color: Theme.surfacePrimary
                radius: Theme.radiusPanel
                border.width: 1
                border.color: Theme.borderSubtle
                Accessible.name: page.playbackController.hasCurrentItem ? qsTr("可恢复媒体：%1，当前位置 %2").arg(page.playbackController.currentTitle).arg(page.formatDuration(page.playbackController.position)) : qsTr("没有可恢复媒体")
                Accessible.role: Accessible.Grouping

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: Theme.md
                    spacing: Theme.md

                    CoverPlaceholder {
                        Layout.preferredWidth: 76
                        Layout.preferredHeight: 76
                        source: page.playbackController.hasCurrentItem ? page.playbackController.currentArtworkUrl : ""
                        accessibleName: page.playbackController.hasCurrentItem ? qsTr("%1 的封面").arg(page.playbackController.currentTitle) : qsTr("恢复媒体封面占位")
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: Theme.xxs
                        Text { text: qsTr("继续播放"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                        Text { Layout.fillWidth: true; text: page.playbackController.hasCurrentItem ? page.playbackController.currentTitle : qsTr("没有可恢复的媒体"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong; elide: Text.ElideRight }
                        Text { Layout.fillWidth: true; text: page.playbackController.hasCurrentItem ? (page.playbackController.currentArtist || qsTr("未知歌手")) + " · " + page.formatDuration(page.playbackController.position) + " / " + page.formatDuration(page.playbackController.duration) : qsTr("恢复会保持停止状态，不会自动播放或增加统计。"); color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.body; elide: Text.ElideRight }
                    }

                    SecondaryButton {
                        text: qsTr("继续播放")
                        enabled: page.playbackController.hasCurrentItem
                        visible: page.playbackController.hasCurrentItem
                        accessibleName: qsTr("继续播放当前已恢复的媒体")
                        onClicked: page.playbackController.play()
                    }
                }
            }

            GridLayout {
                Layout.fillWidth: true
                columns: page.width >= 980 ? 2 : 1
                columnSpacing: Theme.md
                rowSpacing: Theme.md

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 252
                    color: Theme.surfacePrimary
                    radius: Theme.radiusPanel
                    border.width: 1
                    border.color: Theme.borderSubtle

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: Theme.sm
                        spacing: Theme.xs
                        RowLayout {
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: qsTr("最近播放"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong }
                            SecondaryButton { text: qsTr("查看全部"); onClicked: page.navigationRequested("recent") }
                        }
                        ListView {
                            Layout.fillWidth: true
                            Layout.preferredHeight: Math.min(3, page.recentSongsModel.count) * Theme.listRowHeight
                            Layout.maximumHeight: 3 * Theme.listRowHeight
                            clip: true
                            interactive: false
                            model: page.recentSongsModel
                            delegate: SongListRow {
                                id: recentRow
                                required property var model
                                width: ListView.view.width
                                title: model.title || qsTr("歌曲信息不可用")
                                artist: model.artist || qsTr("未知歌手")
                                album: model.album || qsTr("未知专辑")
                                durationText: page.formatDuration(Number(model.duration || 0))
                                sourceLabel: page.sourceName(model.source)
                                coverSource: model.artworkUrl || ""
                                unavailable: !Boolean(model.available)
                                playing: page.playbackController.hasCurrentItem && page.playbackController.currentItemId === String(model.trackKey)
                                favorite: {
                                    page.favoriteStatus.revision
                                    return page.favoriteStatus.isFavorite(String(model.trackKey))
                                }
                                favoriteActionEnabled: page.favoriteActions.canFavorite(String(model.trackKey))
                                playActionEnabled: Boolean(model.available)
                                onPlayRequested: page.playbackController.playTrack(String(model.trackKey))
                                onFavoriteRequested: page.favoriteActions.toggleFavorite(String(model.trackKey))
                                onMoreRequested: recentMenu.popupFor(recentRow)
                                TrackActionMenu {
                                    id: recentMenu
                                    parent: Overlay.overlay
                                    playbackController: page.playbackController
                                    favoriteActions: page.favoriteActions
                                    trackKey: String(recentRow.model.trackKey)
                                    trackTitle: recentRow.title
                                    available: Boolean(recentRow.model.available)
                                    favorite: recentRow.favorite
                                    onNoticeRequested: function(message, tone) { page.noticeRequested(message, tone) }
                                }
                            }
                        }
                        Text { Layout.alignment: Qt.AlignHCenter | Qt.AlignVCenter; visible: page.recentSongsModel.empty; text: qsTr("还没有播放记录"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.body }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 252
                    color: Theme.surfacePrimary
                    radius: Theme.radiusPanel
                    border.width: 1
                    border.color: Theme.borderSubtle

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: Theme.sm
                        spacing: Theme.xs
                        RowLayout {
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: qsTr("收藏"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong }
                            SecondaryButton { text: qsTr("查看全部"); onClicked: page.navigationRequested("favorites") }
                        }
                        ListView {
                            Layout.fillWidth: true
                            Layout.preferredHeight: Math.min(3, page.favoriteSongsModel.count) * Theme.listRowHeight
                            Layout.maximumHeight: 3 * Theme.listRowHeight
                            clip: true
                            interactive: false
                            model: page.favoriteSongsModel
                            delegate: SongListRow {
                                id: favoriteRow
                                required property var model
                                width: ListView.view.width
                                title: model.title || qsTr("歌曲信息不可用")
                                artist: model.artist || qsTr("未知歌手")
                                album: model.album || qsTr("未知专辑")
                                durationText: page.formatDuration(Number(model.duration || 0))
                                sourceLabel: page.sourceName(model.source)
                                coverSource: model.artworkUrl || ""
                                unavailable: !Boolean(model.available)
                                favorite: true
                                playing: page.playbackController.hasCurrentItem && page.playbackController.currentItemId === String(model.trackKey)
                                favoriteActionEnabled: page.favoriteActions.canFavorite(String(model.trackKey))
                                playActionEnabled: Boolean(model.available)
                                onPlayRequested: page.playbackController.playTrack(String(model.trackKey))
                                onFavoriteRequested: page.favoriteActions.toggleFavorite(String(model.trackKey))
                                onMoreRequested: favoriteMenu.popupFor(favoriteRow)
                                TrackActionMenu {
                                    id: favoriteMenu
                                    parent: Overlay.overlay
                                    playbackController: page.playbackController
                                    favoriteActions: page.favoriteActions
                                    trackKey: String(favoriteRow.model.trackKey)
                                    trackTitle: favoriteRow.title
                                    available: Boolean(favoriteRow.model.available)
                                    favorite: true
                                    onNoticeRequested: function(message, tone) { page.noticeRequested(message, tone) }
                                }
                            }
                        }
                        Text { Layout.alignment: Qt.AlignHCenter | Qt.AlignVCenter; visible: page.favoriteSongsModel.empty; text: qsTr("还没有收藏歌曲"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.body }
                    }
                }
            }

        }
    }
}
