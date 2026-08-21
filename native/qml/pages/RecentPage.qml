pragma ComponentBehavior: Bound

import QtQuick
import LoopNull.Components 1.0

PageFrame {
    id: page

    required property var songsModel
    required property var playbackController
    required property var favoriteStatus
    required property var favoriteActions
    readonly property bool supportsSearch: false
    readonly property string searchText: ""
    signal navigationRequested(string pageKey)
    signal noticeRequested(string message, string tone)

    pageTitle: qsTr("最近播放")
    purpose: qsTr("记录按真实播放开始时间排序；浏览、选择和滚动本页不会增加最近记录或播放次数。")

    function applySearchText(unusedText) { }
    function clearSearch() { }
    function clearSelection() { songList.clearSelection() }
    function takeFocus() { songList.takeFocus() }

    FormalSongList {
        id: songList
        anchors.fill: parent
        songsModel: page.songsModel
        playbackController: page.playbackController
        favoriteStatus: page.favoriteStatus
        favoriteActions: page.favoriteActions
        onNoticeRequested: function(message, tone) { page.noticeRequested(message, tone) }
        detailRoleName: "lastPlayedAtUtc"
        detailFormatter: function(value, rowModel) {
            const parsed = new Date(value)
            const timeText = isNaN(parsed.getTime()) ? qsTr("时间未知") : Qt.formatDateTime(parsed, "yyyy-MM-dd HH:mm")
            return qsTr("%1 · %2 次").arg(timeText).arg(Number(rowModel.playCount || 0))
        }
        emptyTitle: qsTr("还没有播放记录")
        emptyDescription: qsTr("开始播放歌曲后，记录会显示在这里")
    }
}
