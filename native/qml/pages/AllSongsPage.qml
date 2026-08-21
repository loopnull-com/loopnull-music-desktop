pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

PageFrame {
    id: page

    required property var songsModel
    required property var playbackController
    required property var favoriteStatus
    required property var favoriteActions
    signal noticeRequested(string message, string tone)
    readonly property bool supportsSearch: true
    readonly property string searchText: songsModel.searchText
    readonly property bool queryActive: searchText.length > 0
        || !songsModel.userEnabled
        || !songsModel.temporaryEnabled
        || songsModel.availabilityFilter !== "all"
        || songsModel.sortOrder !== "title_asc"
    readonly property var sortOptions: [
        { "label": qsTr("标题 A–Z"), "value": "title_asc" },
        { "label": qsTr("标题 Z–A"), "value": "title_desc" },
        { "label": qsTr("歌手"), "value": "artist_asc" },
        { "label": qsTr("专辑"), "value": "album_asc" },
        { "label": qsTr("来源"), "value": "source_asc" }
    ]

    pageTitle: qsTr("全部歌曲")
    purpose: qsTr("跨我的曲库与当前会话浏览真实歌曲；查询使用统一曲库的稳定身份、排序和全局分页。")

    function applySearchText(text) {
        searchDebounce.pendingText = text
        searchDebounce.restart()
    }

    function clearSearch() {
        searchDebounce.stop()
        searchDebounce.pendingText = ""
        songsModel.setSearchText("")
    }

    function clearSelection() {
        songList.clearSelection()
    }

    function takeFocus() {
        songList.takeFocus()
    }

    function sortIndex(value) {
        for (let index = 0; index < sortOptions.length; ++index) {
            if (sortOptions[index].value === value)
                return index
        }
        return 0
    }

    Timer {
        id: searchDebounce
        property string pendingText: ""
        interval: 260
        repeat: false
        onTriggered: page.songsModel.setSearchText(pendingText)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.xs

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: sourceFilters.implicitHeight + Theme.sm * 2
            color: Theme.surfacePrimary
            radius: Theme.radiusPanel
            border.width: 1
            border.color: Theme.borderSubtle
            Accessible.name: qsTr("歌曲来源、可用性和排序筛选")
            Accessible.role: Accessible.Grouping

            RowLayout {
                id: sourceFilters
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Theme.sm
                anchors.rightMargin: Theme.sm
                spacing: Theme.xs

                Text {
                    visible: page.width >= 760
                    text: qsTr("来源")
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                }

                AppButton {
                    text: page.width < 760 ? qsTr("我的") : qsTr("我的曲库")
                    selected: page.songsModel.userEnabled
                    accessibleName: qsTr("筛选我的曲库，当前%1").arg(selected ? qsTr("已包含") : qsTr("未包含"))
                    onClicked: page.songsModel.setUserEnabled(!page.songsModel.userEnabled)
                }

                AppButton {
                    text: page.width < 760 ? qsTr("临时") : qsTr("临时歌曲")
                    selected: page.songsModel.temporaryEnabled
                    accessibleName: qsTr("筛选临时歌曲，当前%1").arg(selected ? qsTr("已包含") : qsTr("未包含"))
                    onClicked: page.songsModel.setTemporaryEnabled(!page.songsModel.temporaryEnabled)
                }

                Item { Layout.fillWidth: true }

                AppComboBox {
                    id: availabilityBox
                    Layout.preferredWidth: page.width < 760 ? 104 : 132
                    accessibleName: qsTr("可用性筛选")
                    model: [qsTr("全部状态"), qsTr("仅可用"), qsTr("仅不可用")]
                    currentIndex: page.songsModel.availabilityFilter === "available" ? 1 : page.songsModel.availabilityFilter === "unavailable" ? 2 : 0
                    onActivated: function(index) { page.songsModel.setAvailabilityFilter(index === 1 ? "available" : index === 2 ? "unavailable" : "all") }
                }

                AppComboBox {
                    id: sortBox
                    Layout.preferredWidth: page.width < 760 ? 112 : 144
                    accessibleName: qsTr("歌曲排序")
                    model: page.sortOptions
                    textRole: "label"
                    currentIndex: page.sortIndex(page.songsModel.sortOrder)
                    onActivated: function(index) { page.songsModel.setSortOrder(page.sortOptions[index].value) }
                }

                SecondaryButton {
                    visible: page.queryActive
                    text: qsTr("重置")
                    accessibleName: qsTr("重置搜索、筛选和排序")
                    onClicked: page.songsModel.clearQuery()
                }
            }
        }

        FormalSongList {
            id: songList
            objectName: "allSongsFormalList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            songsModel: page.songsModel
            playbackController: page.playbackController
            favoriteStatus: page.favoriteStatus
            favoriteActions: page.favoriteActions
            onNoticeRequested: function(message, tone) { page.noticeRequested(message, tone) }
            queryActive: page.queryActive
            emptyTitle: qsTr("曲库中还没有歌曲")
            emptyDescription: qsTr("导入到我的曲库或本次会话中的歌曲会显示在这里。")
            searchEmptyTitle: qsTr("没有找到匹配的歌曲")
            searchEmptyDescription: qsTr("尝试修改搜索关键词或筛选条件")
        }
    }
}
