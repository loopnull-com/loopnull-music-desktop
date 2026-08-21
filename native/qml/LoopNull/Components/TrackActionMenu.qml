import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0
import LoopNull.Components 1.0

Menu {
    id: menu

    required property var playbackController
    required property var favoriteActions
    property string trackKey: ""
    property string trackTitle: qsTr("歌曲")
    property bool available: false
    property bool favorite: false
    readonly property bool favoriteAllowed: favoriteActions.canFavorite(trackKey)
    signal noticeRequested(string message, string tone)

    implicitWidth: playItem.implicitWidth + leftPadding + rightPadding

    function popupFor(anchorItem) {
        if (!anchorItem || !menu.parent)
            return

        const anchorTopLeft = anchorItem.mapToItem(menu.parent, 0, 0)
        const anchorBottomRight = anchorItem.mapToItem(
            menu.parent,
            anchorItem.width,
            anchorItem.height
        )
        const edgeMargin = Theme.xs
        const maximumX = Math.max(edgeMargin, menu.parent.width - menu.implicitWidth - edgeMargin)
        const desiredX = anchorBottomRight.x - menu.implicitWidth
        const desiredBelowY = anchorBottomRight.y
        const desiredAboveY = anchorTopLeft.y - menu.implicitHeight
        const maximumY = Math.max(edgeMargin, menu.parent.height - menu.implicitHeight - edgeMargin)

        menu.x = Math.max(edgeMargin, Math.min(desiredX, maximumX))
        menu.y = desiredBelowY + menu.implicitHeight <= menu.parent.height - edgeMargin
            ? desiredBelowY
            : Math.max(edgeMargin, Math.min(desiredAboveY, maximumY))
        menu.open()
    }

    padding: Theme.xxs

    background: Rectangle {
        color: Theme.surfaceElevated
        radius: Theme.radiusControl
        border.width: 1
        border.color: Theme.borderStrong
    }

    AppMenuItem {
        id: playItem
        text: qsTr("立即播放")
        iconSource: Icons.play
        enabled: menu.available
        accessibleName: enabled ? qsTr("立即播放 %1").arg(menu.trackTitle) : qsTr("%1 当前不可播放").arg(menu.trackTitle)
        onTriggered: menu.playbackController.playTrack(menu.trackKey)
    }

    AppMenuItem {
        text: qsTr("下一首播放")
        iconSource: Icons.next
        enabled: menu.available
        accessibleName: enabled ? qsTr("将 %1 添加为下一首").arg(menu.trackTitle) : qsTr("%1 当前不能添加为下一首").arg(menu.trackTitle)
        onTriggered: {
            const occurrenceId = menu.playbackController.enqueueNextTrack(menu.trackKey)
            if (occurrenceId.length > 0)
                menu.noticeRequested(qsTr("已添加为下一首。"), "success")
        }
    }

    AppMenuItem {
        text: qsTr("添加到队列末尾")
        iconSource: Icons.queue
        enabled: menu.available
        accessibleName: enabled ? qsTr("将 %1 添加到队列末尾").arg(menu.trackTitle) : qsTr("%1 当前不能添加到队列").arg(menu.trackTitle)
        onTriggered: {
            const occurrenceId = menu.playbackController.enqueueTrack(menu.trackKey)
            if (occurrenceId.length > 0)
                menu.noticeRequested(qsTr("已添加到播放队列。"), "success")
        }
    }

    MenuSeparator { }

    AppMenuItem {
        text: menu.favorite ? qsTr("取消收藏") : qsTr("添加到收藏")
        iconSource: menu.favorite ? Icons.heartFilled : Icons.heart
        enabled: menu.favoriteAllowed
        accessibleName: enabled ? text + " " + menu.trackTitle : qsTr("临时歌曲不能加入长期收藏")
        onTriggered: menu.favoriteActions.toggleFavorite(menu.trackKey)
    }
}
