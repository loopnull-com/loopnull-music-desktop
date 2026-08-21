pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

Rectangle {
    id: sidebar

    property bool collapsed: false
    property string currentPageKey: "home"
    signal pageRequested(string pageKey)

    readonly property var navigationItems: [
        { "key": "home", "label": qsTr("首页"), "icon": Icons.home },
        { "key": "all_songs", "label": qsTr("全部歌曲"), "icon": Icons.songs },
        { "key": "user_library", "label": qsTr("我的曲库"), "icon": Icons.library },
        { "key": "temporary", "label": qsTr("临时歌曲"), "icon": Icons.temporary },
        { "key": "favorites", "label": qsTr("收藏"), "icon": Icons.heart },
        { "key": "recent", "label": qsTr("最近播放"), "icon": Icons.recent },
        { "key": "settings", "label": qsTr("设置"), "icon": Icons.settings }
    ]

    color: Theme.navigationBackground
    Accessible.name: qsTr("主导航")
    Accessible.role: Accessible.Pane

    function moveFocus(fromIndex, offset) {
        const count = navigationRepeater.count
        if (count === 0)
            return
        const targetIndex = (fromIndex + offset + count) % count
        const target = navigationRepeater.itemAt(targetIndex)
        if (target)
            target.forceActiveFocus(Qt.TabFocusReason)
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.leftMargin: sidebar.collapsed ? 0 : Theme.xs
        anchors.rightMargin: sidebar.collapsed ? 0 : Theme.xs
        anchors.topMargin: Theme.sm
        anchors.bottomMargin: Theme.sm
        spacing: Theme.xxs

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 52
            spacing: Theme.sm

            Image {
                Layout.preferredWidth: sidebar.collapsed ? Theme.navigationCollapsedWidth : 42
                Layout.preferredHeight: 42
                source: Icons.brandMark
                fillMode: Image.PreserveAspectFit
                Accessible.name: qsTr("LoopNull Music 标志")
                Accessible.role: Accessible.Graphic
            }

            ColumnLayout {
                Layout.fillWidth: true
                visible: !sidebar.collapsed
                spacing: 0

                Text {
                    Layout.fillWidth: true
                    text: "LoopNull Music"
                    color: Theme.textPrimary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.sectionTitle
                    font.weight: Theme.weightStrong
                    elide: Text.ElideRight
                }

                Text {
                    text: qsTr("本地音乐播放器")
                    color: Theme.accent
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.overline
                    font.weight: Theme.weightStrong
                    font.letterSpacing: 0.6
                }
            }
        }

        Item {
            Layout.preferredHeight: Theme.sm
        }

        Repeater {
            id: navigationRepeater
            model: sidebar.navigationItems

            delegate: NavigationItem {
                id: navigationItem
                required property var modelData
                required property int index

                Layout.fillWidth: true
                navigationKey: modelData.key
                text: modelData.label
                iconSource: modelData.icon
                selected: sidebar.currentPageKey === modelData.key
                collapsed: sidebar.collapsed
                accessibleName: selected ? qsTr("%1，当前页面").arg(modelData.label) : modelData.label
                onClicked: sidebar.pageRequested(modelData.key)

                Keys.onUpPressed: function(event) {
                    sidebar.moveFocus(index, -1)
                    event.accepted = true
                }
                Keys.onDownPressed: function(event) {
                    sidebar.moveFocus(index, 1)
                    event.accepted = true
                }

                HoverHandler {
                    id: navigationHover
                }

                AppToolTip {
                    parent: navigationItem
                    visible: sidebar.collapsed && navigationHover.hovered
                    text: navigationItem.modelData.label
                }
            }
        }

        Item {
            Layout.fillHeight: true
        }

        Divider {
            Layout.fillWidth: true
        }

        Text {
            Layout.fillWidth: true
            Layout.leftMargin: sidebar.collapsed ? 0 : Theme.xs
            Layout.rightMargin: sidebar.collapsed ? 0 : Theme.xs
            text: sidebar.collapsed ? qsTr("本地") : qsTr("音乐与状态保存在本机")
            color: Theme.textMuted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.caption
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideRight
        }
    }
}
