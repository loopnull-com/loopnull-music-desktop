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

    pageTitle: qsTr("收藏")
    purpose: qsTr("收藏按现有稳定顺序跨来源展示；无法解析或当前不可用的合法歌曲身份仍会保留。")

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
        favoritesAreTrue: true
        detailRoleName: "favoritedAtUtc"
        detailFormatter: function(value, unusedModel) {
            const parsed = new Date(value)
            return isNaN(parsed.getTime()) ? qsTr("收藏时间未知") : Qt.formatDate(parsed, "yyyy-MM-dd")
        }
        emptyTitle: qsTr("还没有收藏歌曲")
        emptyDescription: qsTr("收藏后，可在这里快速找到喜欢的音乐")
    }
}
