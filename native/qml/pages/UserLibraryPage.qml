pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

PageFrame {
    id: page

    required property var songsModel
    required property var playbackController
    required property var favoriteStatus
    required property var favoriteActions
    required property var importController
    readonly property bool supportsSearch: true
    readonly property string searchText: songsModel.searchText
    readonly property int selectedRow: songList.selectedIndex
    readonly property string selectedPublicId: selectedRow >= 0 ? songsModel.getPublicId(selectedRow) : ""
    readonly property string selectedStorageMode: selectedRow >= 0 ? songsModel.getStorageMode(selectedRow) : ""
    readonly property bool selectedAudioMissing: selectedRow >= 0 && songsModel.isAudioMissing(selectedRow)
    readonly property string selectedTitle: selectedRow >= 0 ? songsModel.getTitle(selectedRow) : ""

    signal noticeRequested(string message, string tone)

    pageTitle: qsTr("我的曲库")
    purpose: qsTr("永久歌曲保持原始元数据和存储方式；缺失的引用文件会保留记录，并可安全重新定位。")

    function applySearchText(text) {
        searchDebounce.pendingText = text
        searchDebounce.restart()
    }

    function clearSearch() {
        searchDebounce.stop()
        searchDebounce.pendingText = ""
        songsModel.setSearchText("")
    }

    function clearSelection() { songList.clearSelection() }
    function takeFocus() { songList.takeFocus() }

    function requestImportExitConfirmation() {
        importWorkflow.requestExitConfirmation()
    }

    function storageDetail(value, rowModel) {
        const storage = value === "reference" ? qsTr("引用文件") : value === "managed" ? qsTr("托管副本") : qsTr("存储方式未知")
        if (!rowModel.importedAtUtc)
            return storage
        const parsed = new Date(rowModel.importedAtUtc)
        if (isNaN(parsed.getTime()))
            return storage
        return storage + " · " + Qt.formatDate(parsed, "yyyy-MM-dd")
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

        RowLayout {
            Layout.fillWidth: true
            spacing: Theme.xs

            Text {
                Layout.fillWidth: true
                text: qsTr("导入前会先检查歌曲；存储方式按整个批次选择。")
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.caption
                elide: Text.ElideRight
            }

            PrimaryButton {
                id: importButton
                text: qsTr("导入")
                enabled: !page.importController.hasActiveTask
                accessibleName: qsTr("打开歌曲导入流程，可选择文件或文件夹")
                onClicked: importWorkflow.openForImport(importButton)
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: maintenanceActions.implicitHeight + Theme.xs * 2
            visible: page.selectedRow >= 0
            color: Theme.surfaceSecondary
            radius: Theme.radiusSmall
            border.width: 1
            border.color: Theme.borderSubtle

            RowLayout {
                id: maintenanceActions
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Theme.sm
                anchors.rightMargin: Theme.sm
                spacing: Theme.xs

                Text {
                    Layout.fillWidth: true
                    text: qsTr("已选择：%1").arg(page.selectedTitle || qsTr("歌曲"))
                    color: Theme.textSecondary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.body
                    elide: Text.ElideRight
                }

                SecondaryButton {
                    visible: page.selectedStorageMode === "reference" && page.selectedAudioMissing
                    text: qsTr("重新定位")
                    enabled: !page.importController.hasActiveTask
                    accessibleName: qsTr("为缺失的引用歌曲 %1 选择原歌曲文件").arg(page.selectedTitle)
                    onClicked: page.importController.relocateSong(page.selectedPublicId)
                }

                DangerButton {
                    text: qsTr("从曲库移除")
                    enabled: !page.importController.hasActiveTask
                    accessibleName: qsTr("确认从曲库移除 %1").arg(page.selectedTitle)
                    onClicked: deleteConfirm.open()
                }
            }
        }

        FormalSongList {
            id: songList
            objectName: "userLibrarySongList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            songsModel: page.songsModel
            playbackController: page.playbackController
            favoriteStatus: page.favoriteStatus
            favoriteActions: page.favoriteActions
            onNoticeRequested: function(message, tone) { page.noticeRequested(message, tone) }
            queryActive: page.searchText.length > 0
            detailRoleName: "storageMode"
            detailFormatter: page.storageDetail
            emptyTitle: qsTr("我的曲库中还没有歌曲")
            emptyDescription: qsTr("通过“导入”选择本地 MP3 文件或文件夹")
            searchEmptyTitle: qsTr("没有找到匹配的歌曲")
            searchEmptyDescription: qsTr("尝试修改搜索关键词")
        }
    }

    ImportWorkflowDialog {
        id: importWorkflow
        importController: page.importController
    }

    Dialog {
        id: deleteConfirm
        objectName: "deleteConfirmDialog"
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        width: Math.min(520, parent.width - Theme.lg * 2)
        modal: true
        focus: true
        padding: Theme.lg
        closePolicy: Popup.CloseOnEscape
        title: qsTr("从我的曲库移除歌曲？")

        Overlay.modal: Rectangle { color: Theme.overlay }
        background: Rectangle {
            color: Theme.surfaceElevated
            radius: Theme.radiusDialog
            border.width: 1
            border.color: Theme.borderStrong
        }
        header: Text {
            leftPadding: Theme.lg
            rightPadding: Theme.lg
            topPadding: Theme.lg
            text: deleteConfirm.title
            color: Theme.textPrimary
            font.family: Theme.fontFamily
            font.pixelSize: Theme.sectionTitle
            font.weight: Theme.weightStrong
        }
        contentItem: ColumnLayout {
            spacing: Theme.md
            Text {
                Layout.fillWidth: true
                text: page.selectedStorageMode === "reference"
                    ? qsTr("只会从 LoopNull Music 曲库移除“%1”的记录。用户原始音频文件绝不会被删除。").arg(page.selectedTitle)
                    : qsTr("将从 LoopNull Music 曲库移除“%1”，并按安全规则处理播放器拥有的托管副本。不会提供删除用户原文件的选项。").arg(page.selectedTitle)
                color: Theme.textSecondary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.body
                lineHeightMode: Text.FixedHeight
                lineHeight: Theme.lineHeightBody
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                text: qsTr("收藏、最近播放和队列中的合法歌曲引用不会被级联删除。")
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.caption
                wrapMode: Text.Wrap
            }
        }
        footer: DialogButtonBox {
            padding: Theme.md
            spacing: Theme.xs
            alignment: Qt.AlignRight
            background: Rectangle { color: "transparent" }
            SecondaryButton {
                text: qsTr("取消")
                accessibleName: qsTr("取消移除歌曲")
                onClicked: deleteConfirm.reject()
            }
            DangerButton {
                text: qsTr("确认移除")
                accessibleName: qsTr("确认只按曲库规则移除歌曲")
                onClicked: deleteConfirm.accept()
            }
        }
        onAccepted: Qt.callLater(function() {
            page.importController.deleteSong(page.selectedPublicId)
        })
        onClosed: Qt.callLater(function() { songList.takeFocus() })
    }

    Dialog {
        id: maintenanceProgress
        parent: Overlay.overlay
        x: Math.round((parent.width - width) / 2)
        y: Math.round((parent.height - height) / 2)
        width: Math.min(420, parent.width - Theme.lg * 2)
        modal: true
        focus: true
        closePolicy: Popup.NoAutoClose
        padding: Theme.lg
        property string actionName: ""

        Overlay.modal: Rectangle { color: Theme.overlay }
        background: Rectangle {
            color: Theme.surfaceElevated
            radius: Theme.radiusDialog
            border.width: 1
            border.color: Theme.borderStrong
        }
        contentItem: ColumnLayout {
            spacing: Theme.md
            BusyIndicator { Layout.alignment: Qt.AlignHCenter; running: maintenanceProgress.opened }
            Text {
                Layout.fillWidth: true
                text: maintenanceProgress.actionName === "relocate" ? qsTr("正在验证并重新定位歌曲") : qsTr("正在安全移除歌曲")
                color: Theme.textPrimary
                font.family: Theme.fontFamily
                font.pixelSize: Theme.sectionTitle
                font.weight: Theme.weightStrong
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.Wrap
            }
            Text {
                Layout.fillWidth: true
                text: qsTr("请等待当前安全操作完成。")
                color: Theme.textMuted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.caption
                horizontalAlignment: Text.AlignHCenter
            }
        }
    }

    Connections {
        target: page.importController

        function onMaintenanceStarted(action) {
            maintenanceProgress.actionName = action
            maintenanceProgress.open()
        }

        function onMaintenanceFinished(unusedAction, success, message) {
            maintenanceProgress.close()
            if (success)
                songList.clearSelection()
            page.noticeRequested(message, success ? "success" : "danger")
            Qt.callLater(songList.takeFocus)
        }
    }
}
