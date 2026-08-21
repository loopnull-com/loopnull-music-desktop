import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

ItemDelegate {
    id: row

    property string title: qsTr("未命名歌曲")
    property string artist: qsTr("未知歌手")
    property string album: qsTr("未知专辑")
    property string durationText: "0:00"
    property string sourceLabel: qsTr("我的曲库")
    property string detailLabel: ""
    property url coverSource
    property bool selected: false
    property bool playing: false
    property bool favorite: false
    property bool unavailable: false
    property bool forceHover: false
    property bool showHoverActions: hovered || forceHover
    property bool showFavoriteAction: true
    property bool favoriteActionEnabled: true
    property bool showPlayAction: true
    property bool playActionEnabled: true
    property bool showMoreAction: true
    property bool moreActionEnabled: true
    signal playRequested
    signal favoriteRequested
    signal moreRequested

    width: parent ? parent.width : 900
    implicitHeight: Theme.listRowHeight
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    enabled: true

    Accessible.name: title + "，" + artist + "，" + album + "，" + durationText + "，" + sourceLabel + "，" + (unavailable ? qsTr("不可用") : playing ? qsTr("正在播放") : qsTr("可用")) + "，" + (favorite ? qsTr("已收藏") : qsTr("未收藏"))
    Accessible.description: unavailable ? qsTr("歌曲文件当前不可用，记录仍被保留。") : ""
    Accessible.role: Accessible.ListItem
    Accessible.selected: selected

    background: Rectangle {
        color: row.down ? Theme.surfacePressed : row.selected || row.playing ? Theme.surfaceSelected : row.hovered || row.forceHover ? Theme.surfaceHover : "transparent"
        radius: Theme.radiusSmall

        Rectangle {
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            width: 3
            height: 32
            radius: width / 2
            color: Theme.accent
            visible: row.playing
        }

        FocusRing {
            anchors.fill: parent
            active: row.activeFocus
        }
    }

    contentItem: RowLayout {
        anchors.fill: parent
        anchors.leftMargin: Theme.sm
        anchors.rightMargin: Theme.xs
        spacing: Theme.sm

        Rectangle {
            Layout.preferredWidth: 18
            Layout.preferredHeight: 18
            color: row.selected ? Theme.accent : "transparent"
            radius: Theme.radiusSmall
            border.width: 1
            border.color: row.selected ? Theme.accent : Theme.borderStrong

            Image {
                anchors.centerIn: parent
                width: 13
                height: 13
                visible: row.selected
                source: Icons.check
            }
        }

        CoverPlaceholder {
            Layout.preferredWidth: Theme.coverRow
            Layout.preferredHeight: Theme.coverRow
            source: row.coverSource
            accessibleName: row.title + qsTr(" 的封面")
        }

        ColumnLayout {
            Layout.fillWidth: true
            Layout.minimumWidth: 170
            spacing: 0

            Text {
                Layout.fillWidth: true
                text: row.title
                color: row.unavailable ? Theme.textMuted : Theme.textPrimary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.body
                font.weight: row.playing ? Theme.weightStrong : Theme.weightRegular
                elide: Text.ElideRight
                maximumLineCount: 1
            }

            RowLayout {
                Layout.fillWidth: true
                visible: row.width < 760 || row.playing || row.unavailable
                spacing: Theme.xs

                Text {
                    Layout.fillWidth: true
                    visible: row.width < 760
                    text: row.artist
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.metadata
                    elide: Text.ElideRight
                }

                StatusBadge {
                    visible: row.playing || row.unavailable
                    text: row.unavailable ? qsTr("不可用") : qsTr("正在播放")
                    tone: row.unavailable ? "danger" : "accent"
                }
            }
        }

        Text {
            Layout.preferredWidth: Math.min(180, Math.max(110, row.width * 0.16))
            visible: row.width >= 760
            text: row.artist
            color: row.unavailable ? Theme.textMuted : Theme.textSecondary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.body
            elide: Text.ElideRight
        }

        Text {
            Layout.preferredWidth: Math.min(170, Math.max(100, row.width * 0.14))
            visible: row.width >= 900
            text: row.album
            color: Theme.textSecondary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.body
            elide: Text.ElideRight
        }

        Text {
            Layout.preferredWidth: 72
            visible: row.width >= 1040
            text: row.sourceLabel
            color: Theme.textMuted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.metadata
            elide: Text.ElideRight
        }

        Text {
            Layout.preferredWidth: Math.min(170, Math.max(96, row.width * 0.14))
            visible: row.detailLabel.length > 0 && row.width >= 900
            text: row.detailLabel
            color: Theme.textMuted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.metadata
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignRight
        }

        Text {
            Layout.preferredWidth: 42
            text: row.durationText
            color: Theme.textMuted
            font.family: Theme.numericFontFamily
            font.pixelSize: Theme.metadata
            font.features: {
                "tnum": 1
            }
            horizontalAlignment: Text.AlignRight
        }

        IconButton {
            Layout.preferredWidth: Theme.iconButtonSize
            Layout.preferredHeight: Theme.iconButtonSize
            iconSource: row.favorite ? Icons.heartFilled : Icons.heart
            accessibleName: row.favorite ? qsTr("从收藏中移除") : qsTr("添加到收藏")
            selected: row.favorite
            visible: row.showFavoriteAction
            enabled: row.favoriteActionEnabled
            onClicked: row.favoriteRequested()
        }

        IconButton {
            Layout.preferredWidth: Theme.iconButtonSize
            Layout.preferredHeight: Theme.iconButtonSize
            visible: row.showPlayAction && row.showHoverActions
            enabled: row.playActionEnabled && !row.unavailable
            iconSource: Icons.play
            accessibleName: qsTr("播放 %1").arg(row.title)
            onClicked: row.playRequested()
        }

        IconButton {
            Layout.preferredWidth: Theme.iconButtonSize
            Layout.preferredHeight: Theme.iconButtonSize
            iconSource: Icons.more
            accessibleName: qsTr("%1 的更多操作").arg(row.title)
            visible: row.showMoreAction
            enabled: row.moreActionEnabled
            onClicked: row.moreRequested()
        }
    }

    AppToolTip {
        parent: row
        visible: row.hovered
        text: qsTr("标题：%1\n歌手：%2\n专辑：%3\n来源：%4%5")
            .arg(row.title)
            .arg(row.artist)
            .arg(row.album)
            .arg(row.sourceLabel)
            .arg(row.unavailable ? qsTr("\n状态：歌曲文件当前不可用；曲库记录不会被自动删除。") : "")
    }
}
