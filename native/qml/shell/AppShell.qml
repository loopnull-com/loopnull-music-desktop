pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import LoopNull.Design 1.0
import LoopNull.Components 1.0

ApplicationWindow {
    id: root

    required property string runtimeModeName
    required property int initialWindowWidth
    required property int initialWindowHeight
    required property int minimumWindowWidth
    required property int minimumWindowHeight
    required property var navigationController
    required property var desktopIntegrationController
    required property var playbackController
    required property var unifiedSongsModel
    required property var userSongsModel
    required property var temporarySongsModel
    required property var favoriteSongsModel
    required property var recentSongsModel
    required property var librarySummary
    required property var favoriteStatus
    required property var favoriteActions
    required property var queueModel
    required property var importController
    required property string applicationVersion
    required property string dataLocationLabel
    property int activationCount: 0
    property int lastActivationArgumentCount: 0
    property bool queueOpen: false
    property var queueReturnTarget: null
    property string lastPlaybackErrorCode: ""
    property double lastPlaybackErrorAt: 0

    readonly property bool compactLayout: width < Theme.navigationCollapseBreakpoint
    readonly property bool queuePushMode: width >= Theme.queuePushBreakpoint
    readonly property int sidebarWidth: compactLayout ? Theme.navigationCollapsedWidth : Theme.navigationWidth
    readonly property int queueWidth: compactLayout ? Theme.queuePanelCompactWidth : Theme.queuePanelWidth
    readonly property int chromeHeight: compactLayout ? Theme.compactTopBarHeight : Theme.topBarHeight
    readonly property int footerHeight: compactLayout ? Theme.compactPlayerBarHeight : Theme.playerBarHeight
    readonly property string currentPageKey: navigationController.currentKey
    readonly property int pageGeneration: pageHost.pageGeneration

    width: initialWindowWidth
    height: initialWindowHeight
    minimumWidth: minimumWindowWidth
    minimumHeight: minimumWindowHeight
    visible: false
    color: Theme.windowBackground
    title: qsTr("LoopNull Music")

    function requestNavigation(pageKey) {
        navigationController.navigate(pageKey)
    }

    function openQueue(opener) {
        queueReturnTarget = opener
        queueOpen = true
        Qt.callLater(queueDrawer.takeFocus)
    }

    function closeQueue() {
        if (!queueOpen)
            return
        queueOpen = false
        const target = queueReturnTarget
        queueReturnTarget = null
        if (target)
            Qt.callLater(function() { target.forceActiveFocus(Qt.TabFocusReason) })
    }

    function showToast(message, tone) {
        toast.message = message
        toast.tone = tone || "neutral"
        toast.visible = true
        toastTimer.restart()
    }

    function textInputHasFocus() {
        const item = root.activeFocusItem
        return item instanceof TextInput || item instanceof TextEdit
    }

    onClosing: function(close) {
        if (desktopIntegrationController.handleWindowClose()) {
            close.accepted = false
            return
        }
        if (importController.hasActiveTask && !importController.exitAuthorized) {
            close.accepted = false
            pageHost.requestImportExitConfirmation()
        }
    }

    Shortcut {
        sequence: "Ctrl+F"
        onActivated: {
            if (pageHost.searchSupported)
                topBar.focusSearch()
            else
                root.showToast(qsTr("当前页面不提供搜索。"), "neutral")
        }
    }

    Shortcut {
        sequence: "Ctrl+Space"
        enabled: !root.textInputHasFocus()
        onActivated: {
            if (root.playbackController.hasCurrentItem)
                root.playbackController.togglePlayPause()
        }
    }

    Shortcut {
        sequence: "Ctrl+Left"
        enabled: !root.textInputHasFocus() && root.playbackController.canGoPrevious
        onActivated: root.playbackController.previous()
    }

    Shortcut {
        sequence: "Ctrl+Right"
        enabled: !root.textInputHasFocus() && root.playbackController.canGoNext
        onActivated: root.playbackController.next()
    }

    Shortcut {
        sequence: "Ctrl+M"
        enabled: !root.textInputHasFocus()
        onActivated: root.playbackController.setMuted(!root.playbackController.muted)
    }

    Shortcut {
        sequence: "Escape"
        enabled: root.queueOpen
        onActivated: root.closeQueue()
    }

    Shortcut {
        sequence: "Escape"
        enabled: !root.queueOpen
        onActivated: {
            if (!topBar.clearSearch()) {
                pageHost.clearCurrentSelection()
                pageHost.takeFocus()
            }
        }
    }

    Connections {
        target: root.desktopIntegrationController
        ignoreUnknownSignals: true

        function onSettingsError(message) {
            root.showToast(message, "danger")
        }
    }

    Connections {
        target: root.navigationController
        ignoreUnknownSignals: true

        function onCurrentKeyChanged() {
            Qt.callLater(pageHost.takeFocus)
        }

        function onNavigationError(unusedCode, message) {
            root.showToast(message, "danger")
        }
    }

    Connections {
        target: root.playbackController
        ignoreUnknownSignals: true

        function onErrorChanged() {
            if (!root.playbackController.hasError) {
                root.lastPlaybackErrorCode = ""
                return
            }
            const now = Date.now()
            if (root.playbackController.errorCode !== root.lastPlaybackErrorCode || now - root.lastPlaybackErrorAt > 2500) {
                root.lastPlaybackErrorCode = root.playbackController.errorCode
                root.lastPlaybackErrorAt = now
                root.showToast(root.playbackController.errorMessage || qsTr("当前媒体暂时无法使用。"), "danger")
            }
        }

        function onQueuePlaybackBlocked(message) {
            root.showToast(message || qsTr("队列中没有可继续播放的项目。"), "danger")
        }
    }

    Connections {
        target: root.favoriteActions

        function onActionCompleted(unusedTrackKey, unusedFavorite, message) {
            root.showToast(message, "success")
        }

        function onActionFailed(unusedTrackKey, message) {
            root.showToast(message, "danger")
        }
    }

    Connections {
        target: root.importController

        function onExitReady() {
            root.desktopIntegrationController.prepareForExit()
            root.close()
        }
    }

    Item {
        id: shellArea
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.bottom: playerBar.top
        Accessible.name: qsTr("LoopNull Music 本地音乐播放器")
        Accessible.role: Accessible.Application

        Sidebar {
            id: sidebar
            objectName: "formalSidebar"
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            width: root.sidebarWidth
            collapsed: root.compactLayout
            currentPageKey: root.currentPageKey
            enabled: !root.queueOpen || root.queuePushMode
            onPageRequested: function(pageKey) {
                root.requestNavigation(pageKey)
            }
        }

        Item {
            id: primaryArea
            anchors.left: sidebar.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            width: parent.width - sidebar.width - (root.queueOpen && root.queuePushMode ? root.queueWidth : 0)
            enabled: !root.queueOpen || root.queuePushMode

            TopBar {
                id: topBar
                objectName: "formalTopBar"
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                height: root.chromeHeight
                pageKey: root.currentPageKey
                compact: root.compactLayout
                searchSupported: pageHost.searchSupported
                searchText: pageHost.searchText
                onQueueRequested: function(opener) {
                    root.openQueue(opener)
                }
                onSearchUnavailable: root.showToast(qsTr("当前页面暂不支持搜索。"), "neutral")
                onSearchEdited: function(text) {
                    pageHost.applyCurrentSearch(text)
                }
                onSearchEscapeRequested: {
                    if (pageHost.searchText.length > 0)
                        pageHost.clearCurrentSearch()
                    else
                        pageHost.takeFocus()
                }
            }

            PageHost {
                id: pageHost
                objectName: "formalPageHost"
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: topBar.bottom
                anchors.bottom: parent.bottom
                currentPageKey: root.currentPageKey
                playbackController: root.playbackController
                unifiedSongsModel: root.unifiedSongsModel
                userSongsModel: root.userSongsModel
                temporarySongsModel: root.temporarySongsModel
                favoriteSongsModel: root.favoriteSongsModel
                recentSongsModel: root.recentSongsModel
                librarySummary: root.librarySummary
                favoriteStatus: root.favoriteStatus
                favoriteActions: root.favoriteActions
                importController: root.importController
                desktopIntegrationController: root.desktopIntegrationController
                runtimeModeName: root.runtimeModeName
                applicationVersion: root.applicationVersion
                dataLocationLabel: root.dataLocationLabel
                onNavigationRequested: function(pageKey) {
                    root.requestNavigation(pageKey)
                }
                onPageLoadFailed: function(pageKey) {
                    root.showToast(qsTr("页面无法加载，已保留应用导航。"), "danger")
                }
                onNoticeRequested: function(message, tone) {
                    root.showToast(message, tone)
                }
            }
        }

        Rectangle {
            id: queueMask
            anchors.left: sidebar.right
            anchors.right: queueDrawer.left
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            visible: root.queueOpen && !root.queuePushMode
            color: Theme.overlay
            z: Theme.layerFloating
            Accessible.name: qsTr("关闭播放队列的遮罩")
            Accessible.role: Accessible.Button

            TapHandler {
                onTapped: root.closeQueue()
            }
        }

        QueueDrawer {
            id: queueDrawer
            objectName: "formalQueueDrawer"
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            width: Math.min(root.queueWidth, parent.width - root.sidebarWidth)
            visible: root.queueOpen
            playbackController: root.playbackController
            queueModel: root.queueModel
            onCloseRequested: root.closeQueue()
            onNoticeRequested: function(message, tone) { root.showToast(message, tone) }
        }
    }

    PlayerBar {
        id: playerBar
        objectName: "formalPlayerBar"
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        height: root.footerHeight
        compact: root.compactLayout
        queueOpen: root.queueOpen
        playbackController: root.playbackController
        favoriteStatus: root.favoriteStatus
        favoriteActions: root.favoriteActions
        enabled: !root.queueOpen || root.queuePushMode
        onQueueRequested: function(opener) {
            root.openQueue(opener)
        }
        onNoticeRequested: function(message, tone) { root.showToast(message, tone) }
    }

    Item {
        id: dialogLayer
        anchors.fill: parent
        z: Theme.layerDialog
        Accessible.name: qsTr("对话框容器")
    }

    Item {
        id: toastLayer
        anchors.fill: parent
        z: Theme.layerToast

        AppToast {
            id: toast
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: root.footerHeight + Theme.md
            visible: false
        }

        Timer {
            id: toastTimer
            interval: 4200
            onTriggered: toast.visible = false
        }
    }

    Item {
        id: focusLayer
        anchors.fill: parent
        z: Theme.layerFocus
        enabled: false
        Accessible.name: qsTr("键盘焦点层")
    }
}
