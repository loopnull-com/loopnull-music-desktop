pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

Rectangle {
    id: topBar

    property string pageKey: "home"
    property bool compact: false
    property bool searchSupported: false
    property string searchText: ""
    signal queueRequested(var opener)
    signal searchUnavailable
    signal searchEdited(string text)
    signal searchEscapeRequested

    function focusSearch() {
        if (!searchSupported) {
            searchUnavailable()
            return
        }
        searchField.takeFocus()
    }

    function clearSearch() {
        if (searchField.text.length > 0) {
            searchField.text = ""
            searchEdited("")
            return true
        }
        return false
    }

    readonly property var pageTitles: ({
        "home": qsTr("首页"),
        "all_songs": qsTr("全部歌曲"),
        "user_library": qsTr("我的曲库"),
        "temporary": qsTr("临时歌曲"),
        "favorites": qsTr("收藏"),
        "recent": qsTr("最近播放"),
        "settings": qsTr("设置")
    })
    readonly property var pageDescriptions: ({
        "home": qsTr("回到本地音乐的主要入口"),
        "all_songs": qsTr("浏览本机可用的全部歌曲"),
        "user_library": qsTr("管理导入到本机的音乐"),
        "temporary": qsTr("查看本次会话临时打开的歌曲"),
        "favorites": qsTr("快速找到收藏的歌曲"),
        "recent": qsTr("返回最近播放过的音乐"),
        "settings": qsTr("查看应用与播放设置结构")
    })

    color: Theme.windowBackground
    border.width: 0
    Accessible.name: qsTr("页面顶部栏")
    Accessible.role: Accessible.Pane

    RowLayout {
        anchors.fill: parent
        anchors.leftMargin: topBar.compact ? Theme.md : Theme.lg
        anchors.rightMargin: topBar.compact ? Theme.md : Theme.lg
        spacing: Theme.sm

        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 160
            spacing: 0

            Text {
                Layout.fillWidth: true
                text: topBar.pageTitles[topBar.pageKey] || qsTr("首页")
                color: Theme.textPrimary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.pageTitle
                font.weight: Theme.weightDisplay
                elide: Text.ElideRight
                Accessible.name: text
                Accessible.role: Accessible.Heading
            }

            Text {
                Layout.fillWidth: true
                visible: !topBar.compact
                text: topBar.pageDescriptions[topBar.pageKey] || topBar.pageDescriptions.home
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.caption
                elide: Text.ElideRight
            }
        }

        Item {
            visible: topBar.searchSupported
            Layout.preferredWidth: topBar.compact ? 232 : 320
            Layout.minimumWidth: topBar.compact ? 180 : 240
            Layout.maximumWidth: 360
            Layout.fillWidth: topBar.width >= 1200
            implicitHeight: 40

            SearchField {
                id: searchField
                anchors.fill: parent
                enabled: topBar.searchSupported
                hoverEnabled: true
                placeholderText: qsTr("搜索歌曲、歌手或专辑")
                accessibleName: qsTr("搜索当前页面的歌曲、歌手或专辑")
                onTextEdited: function(text) {
                    topBar.searchEdited(text)
                }
                onEscapePressed: {
                    if (!topBar.clearSearch())
                        topBar.searchEscapeRequested()
                }
            }
        }

        Item {
            visible: !topBar.searchSupported
            Layout.preferredWidth: topBar.compact ? 0 : 120
            Layout.fillWidth: topBar.width >= 1200
        }

        IconButton {
            id: queueButton
            iconSource: Icons.queue
            accessibleName: qsTr("打开播放队列")
            onClicked: topBar.queueRequested(queueButton)
        }
    }

    onSearchTextChanged: {
        if (searchField.text !== searchText)
            searchField.text = searchText
    }
}
