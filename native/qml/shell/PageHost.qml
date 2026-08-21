pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import "../pages" as Pages

FocusScope {
    id: host

    property string currentPageKey: "home"
    required property var playbackController
    required property var desktopIntegrationController
    required property var unifiedSongsModel
    required property var userSongsModel
    required property var temporarySongsModel
    required property var favoriteSongsModel
    required property var recentSongsModel
    required property var librarySummary
    required property var favoriteStatus
    required property var favoriteActions
    required property var importController
    required property string runtimeModeName
    required property string applicationVersion
    required property string dataLocationLabel
    readonly property int pageGeneration: 1
    readonly property var currentPage: pageForKey(currentPageKey)
    readonly property bool searchSupported: currentPage ? currentPage.supportsSearch : false
    readonly property string searchText: currentPage ? currentPage.searchText : ""
    signal navigationRequested(string pageKey)
    signal pageLoadFailed(string pageKey)
    signal noticeRequested(string message, string tone)

    Accessible.name: qsTr("当前页面内容")
    Accessible.role: Accessible.Pane

    function indexForKey(key) {
        const keys = ["home", "all_songs", "user_library", "temporary", "favorites", "recent", "settings"]
        const index = keys.indexOf(key)
        return index < 0 ? 0 : index
    }

    function pageForKey(key) {
        return pageStack.itemAt(indexForKey(key))
    }

    function takeFocus() {
        if (currentPage && currentPage.takeFocus)
            currentPage.takeFocus()
        else
            host.forceActiveFocus(Qt.TabFocusReason)
    }

    function applyCurrentSearch(text) {
        if (currentPage && currentPage.supportsSearch)
            currentPage.applySearchText(text)
    }

    function clearCurrentSearch() {
        if (currentPage && currentPage.supportsSearch)
            currentPage.clearSearch()
    }

    function clearCurrentSelection() {
        if (currentPage && currentPage.clearSelection)
            currentPage.clearSelection()
    }

    function requestImportExitConfirmation() {
        const userPage = pageForKey("user_library")
        if (userPage && userPage.requestImportExitConfirmation)
            userPage.requestImportExitConfirmation()
    }

    StackLayout {
        id: pageStack
        anchors.fill: parent
        currentIndex: host.indexForKey(host.currentPageKey)

        Pages.HomePage {
            playbackController: host.playbackController
            librarySummary: host.librarySummary
            favoriteSongsModel: host.favoriteSongsModel
            recentSongsModel: host.recentSongsModel
            favoriteStatus: host.favoriteStatus
            favoriteActions: host.favoriteActions
            onNavigationRequested: function(pageKey) { host.navigationRequested(pageKey) }
            onNoticeRequested: function(message, tone) { host.noticeRequested(message, tone) }
        }

        Pages.AllSongsPage {
            songsModel: host.unifiedSongsModel
            playbackController: host.playbackController
            favoriteStatus: host.favoriteStatus
            favoriteActions: host.favoriteActions
            onNoticeRequested: function(message, tone) { host.noticeRequested(message, tone) }
        }

        Pages.UserLibraryPage {
            songsModel: host.userSongsModel
            playbackController: host.playbackController
            favoriteStatus: host.favoriteStatus
            favoriteActions: host.favoriteActions
            importController: host.importController
            onNoticeRequested: function(message, tone) { host.noticeRequested(message, tone) }
        }

        Pages.TemporaryPage {
            songsModel: host.temporarySongsModel
            playbackController: host.playbackController
            favoriteStatus: host.favoriteStatus
            favoriteActions: host.favoriteActions
            onNoticeRequested: function(message, tone) { host.noticeRequested(message, tone) }
        }

        Pages.FavoritesPage {
            songsModel: host.favoriteSongsModel
            playbackController: host.playbackController
            favoriteStatus: host.favoriteStatus
            favoriteActions: host.favoriteActions
            onNavigationRequested: function(pageKey) { host.navigationRequested(pageKey) }
            onNoticeRequested: function(message, tone) { host.noticeRequested(message, tone) }
        }

        Pages.RecentPage {
            songsModel: host.recentSongsModel
            playbackController: host.playbackController
            favoriteStatus: host.favoriteStatus
            favoriteActions: host.favoriteActions
            onNavigationRequested: function(pageKey) { host.navigationRequested(pageKey) }
            onNoticeRequested: function(message, tone) { host.noticeRequested(message, tone) }
        }

        Pages.SettingsPage {
            playbackController: host.playbackController
            desktopIntegrationController: host.desktopIntegrationController
            runtimeModeName: host.runtimeModeName
            applicationVersion: host.applicationVersion
            dataLocationLabel: host.dataLocationLabel
            onNoticeRequested: function(message, tone) { host.noticeRequested(message, tone) }
        }
    }

    onCurrentPageKeyChanged: {
        Qt.callLater(host.takeFocus)
    }
}
