pragma ComponentBehavior: Bound

import QtQuick
import LoopNull.Components 1.0

PageFrame {
    id: page

    required property var songsModel
    required property var playbackController
    required property var favoriteStatus
    required property var favoriteActions
    signal noticeRequested(string message, string tone)
    readonly property bool supportsSearch: false
    readonly property string searchText: ""

    pageTitle: qsTr("临时歌曲")
    purpose: qsTr("这里仅显示本次进程会话通过外部文件打开的歌曲；页面刷新不会清空会话，也不会写入长期收藏或最近播放。")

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
        emptyTitle: qsTr("暂时没有临时打开的歌曲")
        emptyDescription: qsTr("通过资源管理器打开音乐后，歌曲会显示在这里")
    }
}
