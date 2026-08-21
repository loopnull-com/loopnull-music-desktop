pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import LoopNull.Design 1.0
import LoopNull.Components 1.0

Dialog {
    id: dialog
    objectName: "importWorkflowDialog"

    required property var importController
    property var returnFocusTarget: null
    property bool cancelPromptOpen: false

    readonly property bool taskRunning: importController.state === "inspecting"
        || importController.state === "importing"
        || importController.state === "cancelling"
    readonly property string stepLabel: {
        if (importController.state === "selecting")
            return qsTr("1 / 4 · 选择方式")
        if (importController.state === "inspecting")
            return qsTr("2 / 4 · 检查歌曲")
        if (importController.state === "preview")
            return qsTr("3 / 4 · 确认预览")
        if (importController.state === "importing" || importController.state === "cancelling")
            return qsTr("4 / 4 · 正在导入")
        if (importController.state === "completed")
            return qsTr("4 / 4 · 批次结果")
        return qsTr("导入歌曲")
    }

    function openForImport(opener) {
        returnFocusTarget = opener
        cancelPromptOpen = false
        if (importController.openFlow())
            open()
    }

    function chooseFiles() {
        close()
        importController.selectFiles()
        if (importController.state !== "idle")
            open()
    }

    function chooseFolder() {
        close()
        importController.selectFolder()
        if (importController.state !== "idle")
            open()
    }

    function requestClose() {
        if (taskRunning) {
            cancelPromptOpen = true
            return
        }
        importController.cancelFlow()
    }

    function requestExitConfirmation() {
        if (!opened)
            open()
        importController.requestExitConfirmation()
    }

    parent: Overlay.overlay
    x: Math.max(Theme.md, Math.round((parent.width - width) / 2))
    y: Math.max(Theme.md, Math.round((parent.height - height) / 2))
    width: Math.min(1000, parent.width - Theme.lg * 2)
    height: Math.min(700, parent.height - Theme.lg * 2)
    modal: true
    focus: true
    padding: 0
    closePolicy: taskRunning ? Popup.NoAutoClose : Popup.CloseOnEscape

    Overlay.modal: Rectangle { color: Theme.overlay }

    background: Rectangle {
        color: Theme.surfaceElevated
        radius: Theme.radiusDialog
        border.width: 1
        border.color: Theme.borderStrong
        Accessible.name: qsTr("歌曲导入流程，%1").arg(dialog.stepLabel)
        Accessible.role: Accessible.Dialog
    }

    header: Rectangle {
        implicitHeight: 64
        color: "transparent"

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: Theme.lg
            anchors.rightMargin: Theme.sm
            spacing: Theme.sm

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 1

                Text {
                    text: qsTr("导入到我的曲库")
                    color: Theme.textPrimary
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.sectionTitle
                    font.weight: Theme.weightStrong
                }

                Text {
                    text: dialog.stepLabel
                    color: Theme.textMuted
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.caption
                }
            }

            IconButton {
                iconSource: Icons.close
                accessibleName: dialog.taskRunning ? qsTr("请求取消导入并关闭") : qsTr("关闭导入流程")
                onClicked: dialog.requestClose()
            }
        }
    }

    contentItem: Item {
        id: dialogBody

        StackLayout {
            anchors.fill: parent
            anchors.leftMargin: Theme.lg
            anchors.rightMargin: Theme.lg
            anchors.bottomMargin: Theme.lg
            currentIndex: {
                if (dialog.importController.state === "selecting") return 0
                if (dialog.importController.state === "inspecting") return 1
                if (dialog.importController.state === "preview") return 2
                if (dialog.importController.state === "importing" || dialog.importController.state === "cancelling") return 3
                if (dialog.importController.state === "completed") return 4
                return 5
            }

            Item {
                ColumnLayout {
                    anchors.fill: parent
                    spacing: Theme.md

                    Text {
                        Layout.fillWidth: true
                        text: qsTr("先选择整个批次的保存方式，再选择文件或文件夹。")
                        color: Theme.textSecondary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.body
                        wrapMode: Text.Wrap
                    }

                    SegmentedControl {
                        id: modeControl
                        Layout.fillWidth: true
                        model: [qsTr("引用原文件"), qsTr("复制到播放器")]
                        currentIndex: dialog.importController.storageMode === "managed" ? 1 : 0
                        accessibleName: qsTr("导入模式")
                        onActivated: function(index, unusedValue) {
                            dialog.importController.setStorageMode(index === 0 ? "reference" : "managed")
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: modeExplanation.implicitHeight + Theme.md * 2
                        color: Theme.surfaceSecondary
                        radius: Theme.radiusPanel
                        border.width: 1
                        border.color: Theme.borderSubtle

                        Text {
                            id: modeExplanation
                            anchors.fill: parent
                            anchors.margins: Theme.md
                            text: dialog.importController.storageMode === "reference"
                                ? qsTr("引用原文件\n歌曲仍保存在原位置。移动或删除原文件后，播放器可能无法继续播放。")
                                : qsTr("复制到播放器\n播放器会在自己的数据目录中保存歌曲副本。原文件移动或删除后，播放器中的副本仍可使用。")
                            color: Theme.textSecondary
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.body
                            lineHeightMode: Text.FixedHeight
                            lineHeight: Theme.lineHeightBody
                            wrapMode: Text.Wrap
                        }
                    }

                    Item { Layout.fillHeight: true }

                    Text {
                        Layout.fillWidth: true
                        text: qsTr("文件夹按现有规则检查当前层级，不扫描子文件夹。")
                        color: Theme.textMuted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.caption
                        wrapMode: Text.Wrap
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.xs

                        Item { Layout.fillWidth: true }

                        SecondaryButton {
                            id: chooseFilesButton
                            text: qsTr("导入文件")
                            accessibleName: qsTr("选择一个或多个 MP3 文件进入导入预览")
                            onClicked: dialog.chooseFiles()
                        }

                        PrimaryButton {
                            text: qsTr("导入文件夹")
                            accessibleName: qsTr("选择文件夹进入非递归导入预览")
                            onClicked: dialog.chooseFolder()
                        }
                    }
                }
            }

            Item {
                ColumnLayout {
                    anchors.fill: parent
                    spacing: Theme.md

                    Item { Layout.fillHeight: true }

                    BusyIndicator {
                        Layout.alignment: Qt.AlignHCenter
                        running: true
                        Accessible.name: dialog.importController.currentStage
                    }

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.currentStage
                        color: Theme.textPrimary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.sectionTitle
                        font.weight: Theme.weightStrong
                        horizontalAlignment: Text.AlignHCenter
                    }

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.currentFile
                        color: Theme.textSecondary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.body
                        elide: Text.ElideMiddle
                        horizontalAlignment: Text.AlignHCenter
                    }

                    ProgressBar {
                        Layout.fillWidth: true
                        from: 0
                        to: 1
                        value: dialog.importController.overallProgress
                        indeterminate: dialog.importController.totalCount === 0
                        Accessible.name: qsTr("预览检查进度 %1%").arg(Math.round(value * 100))
                    }

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.totalCount > 0
                            ? qsTr("已检查 %1 / %2").arg(dialog.importController.processedCount).arg(dialog.importController.totalCount)
                            : qsTr("正在读取候选项目")
                        color: Theme.textMuted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.caption
                        horizontalAlignment: Text.AlignHCenter
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Item { Layout.fillWidth: true }
                        DangerButton {
                            text: qsTr("取消检查")
                            accessibleName: qsTr("合作式取消导入预览检查")
                            onClicked: dialog.cancelPromptOpen = true
                        }
                    }

                    Item { Layout.fillHeight: true }
                }
            }

            Item {
                ColumnLayout {
                    anchors.fill: parent
                    spacing: Theme.sm

                    RowLayout {
                        Layout.fillWidth: true

                        Text {
                            Layout.fillWidth: true
                            text: qsTr("共 %1 项，可导入 %2 项").arg(dialog.importController.previewModel.count).arg(dialog.importController.previewModel.includedImportableCount)
                            color: Theme.textSecondary
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.body
                        }

                        StatusBadge {
                            text: dialog.importController.storageMode === "reference" ? qsTr("引用原文件") : qsTr("复制到播放器")
                            tone: "accent"
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 28
                        color: Theme.surfaceSecondary
                        radius: Theme.radiusSmall

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: Theme.sm
                            anchors.rightMargin: Theme.sm
                            spacing: Theme.sm

                            Text { Layout.preferredWidth: 28; text: qsTr("选"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                            Text { Layout.fillWidth: true; text: qsTr("文件 / 歌曲"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                            Text { Layout.preferredWidth: 150; visible: dialog.width >= 840; text: qsTr("歌手 / 专辑"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                            Text { Layout.preferredWidth: 126; text: qsTr("检查状态"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption; horizontalAlignment: Text.AlignRight }
                        }
                    }

                    ListView {
                        id: previewList
                        objectName: "importPreviewList"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        model: dialog.importController.previewModel
                        reuseItems: true
                        cacheBuffer: 240
                        boundsBehavior: Flickable.StopAtBounds
                        focus: true
                        Accessible.name: qsTr("导入预览列表")
                        Accessible.role: Accessible.List

                        delegate: Rectangle {
                            id: previewRow
                            required property int index
                            required property var model

                            width: previewList.width
                            height: 72
                            color: index % 2 === 0 ? "transparent" : Theme.surfacePrimary
                            radius: Theme.radiusSmall
                            Accessible.name: (previewRow.model.fileName || qsTr("未知文件")) + "，" + (previewRow.model.title || qsTr("未知标题")) + "，" + (previewRow.model.artist || qsTr("未知歌手")) + "，" + (previewRow.model.album || qsTr("未知专辑")) + "，" + previewRow.model.statusLabel + (previewRow.model.reason.length > 0 ? "，" + previewRow.model.reason : "")
                            Accessible.role: Accessible.ListItem

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: Theme.sm
                                anchors.rightMargin: Theme.sm
                                spacing: Theme.sm

                                CheckBox {
                                    Layout.preferredWidth: 28
                                    checked: Boolean(previewRow.model.included)
                                    enabled: Boolean(previewRow.model.importable)
                                    Accessible.name: qsTr("在本批次中包含 %1").arg(previewRow.model.fileName)
                                    onClicked: dialog.importController.previewModel.setIncluded(previewRow.index, checked)
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 1

                                    Text {
                                        Layout.fillWidth: true
                                        text: previewRow.model.fileName
                                        color: Theme.textPrimary
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.body
                                        font.weight: Theme.weightStrong
                                        elide: Text.ElideMiddle
                                    }

                                    Text {
                                        Layout.fillWidth: true
                                        text: (previewRow.model.title || qsTr("尚未读取标题")) + " · " + (previewRow.model.formatName || qsTr("未知格式")) + (previewRow.model.duration > 0 ? " · " + Math.floor(previewRow.model.duration / 60000) + ":" + String(Math.floor(previewRow.model.duration / 1000) % 60).padStart(2, "0") : "")
                                        color: Theme.textSecondary
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.metadata
                                        elide: Text.ElideRight
                                    }

                                    Text {
                                        Layout.fillWidth: true
                                        visible: previewRow.model.reason.length > 0
                                        text: previewRow.model.reason
                                        color: previewRow.model.importable ? Theme.textMuted : Theme.warning
                                        font.family: Theme.fontFamily
                                        font.pixelSize: Theme.metadata
                                        elide: Text.ElideRight
                                    }
                                }

                                ColumnLayout {
                                    Layout.preferredWidth: 150
                                    visible: dialog.width >= 840
                                    spacing: 1
                                    Text { Layout.fillWidth: true; text: previewRow.model.artist || qsTr("未知歌手"); color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.metadata; elide: Text.ElideRight }
                                    Text { Layout.fillWidth: true; text: previewRow.model.album || qsTr("未知专辑"); color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.metadata; elide: Text.ElideRight }
                                }

                                StatusBadge {
                                    Layout.preferredWidth: 126
                                    text: previewRow.model.statusLabel
                                    tone: previewRow.model.importable ? "success" : previewRow.model.duplicate ? "neutral" : previewRow.model.status === "checking" || previewRow.model.status === "waiting" ? "accent" : "danger"
                                }
                            }

                            HoverHandler { id: previewMouse }

                            AppToolTip {
                                parent: previewRow
                                visible: previewMouse.hovered
                                text: (previewRow.model.fileName || qsTr("未知文件")) + (previewRow.model.reason.length > 0 ? "\n" + previewRow.model.reason : "")
                            }
                        }

                        ScrollIndicator.vertical: ScrollIndicator { }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.xs

                        SecondaryButton {
                            text: qsTr("取消预览")
                            accessibleName: qsTr("取消整个导入预览")
                            onClicked: dialog.importController.cancelFlow()
                        }

                        Item { Layout.fillWidth: true }

                        PrimaryButton {
                            text: qsTr("确认导入 %1 项").arg(dialog.importController.previewModel.includedImportableCount)
                            enabled: dialog.importController.canConfirm
                            accessibleName: enabled ? text : qsTr("没有可导入项目，确认按钮不可用")
                            onClicked: dialog.importController.confirmImport()
                        }
                    }
                }
            }

            Item {
                ColumnLayout {
                    anchors.fill: parent
                    spacing: Theme.md

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.currentStage
                        color: Theme.textPrimary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.sectionTitle
                        font.weight: Theme.weightStrong
                    }

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.currentFile || qsTr("正在准备下一项")
                        color: Theme.textSecondary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.body
                        elide: Text.ElideMiddle
                    }

                    ProgressBar {
                        Layout.fillWidth: true
                        from: 0
                        to: 1
                        value: dialog.importController.overallProgress
                        Accessible.name: qsTr("总体导入进度 %1%").arg(Math.round(value * 100))
                    }

                    GridLayout {
                        Layout.fillWidth: true
                        columns: dialog.width < 760 ? 3 : 6
                        columnSpacing: Theme.xs
                        rowSpacing: Theme.xs

                        Repeater {
                            model: [
                                { "label": qsTr("已处理"), "value": dialog.importController.processedCount + " / " + dialog.importController.totalCount },
                                { "label": qsTr("成功"), "value": dialog.importController.successCount },
                                { "label": qsTr("重复"), "value": dialog.importController.duplicateCount },
                                { "label": qsTr("跳过"), "value": dialog.importController.skippedCount },
                                { "label": qsTr("失败"), "value": dialog.importController.failedCount },
                                { "label": qsTr("模式"), "value": dialog.importController.storageMode === "reference" ? qsTr("引用") : qsTr("复制") }
                            ]

                            delegate: Rectangle {
                                id: summaryCard
                                required property var modelData
                                Layout.fillWidth: true
                                Layout.preferredHeight: 62
                                color: Theme.surfaceSecondary
                                radius: Theme.radiusSmall
                                Column {
                                    anchors.centerIn: parent
                                    spacing: 2
                                    Text { anchors.horizontalCenter: parent.horizontalCenter; text: summaryCard.modelData.value; color: Theme.textPrimary; font.family: Theme.numericFontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong }
                                    Text { anchors.horizontalCenter: parent.horizontalCenter; text: summaryCard.modelData.label; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.caption }
                                }
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.state === "cancelling"
                            ? qsTr("正在等待当前安全边界完成；已提交的歌曲会保留。")
                            : qsTr("任务在后台执行。可以继续查看进度，也可以合作式取消。")
                        color: Theme.textMuted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.caption
                        wrapMode: Text.Wrap
                    }

                    Item { Layout.fillHeight: true }

                    RowLayout {
                        Layout.fillWidth: true
                        Item { Layout.fillWidth: true }
                        DangerButton {
                            text: dialog.importController.state === "cancelling" ? qsTr("正在取消") : qsTr("取消导入")
                            enabled: dialog.importController.state === "importing"
                            accessibleName: qsTr("合作式取消导入任务")
                            onClicked: dialog.cancelPromptOpen = true
                        }
                    }
                }
            }

            Item {
                ColumnLayout {
                    anchors.fill: parent
                    spacing: Theme.sm

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.resultModel.failedCount > 0 && dialog.importController.resultModel.successCount > 0
                            ? qsTr("部分歌曲已成功导入")
                            : dialog.importController.resultModel.failedCount > 0
                                ? qsTr("导入完成，但存在失败项")
                                : qsTr("导入完成")
                        color: Theme.textPrimary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.sectionTitle
                        font.weight: Theme.weightStrong
                    }

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.lastMessage
                        color: Theme.textSecondary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.body
                        wrapMode: Text.Wrap
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.xs
                        StatusBadge { text: qsTr("成功 %1").arg(dialog.importController.resultModel.successCount); tone: "success" }
                        StatusBadge { text: qsTr("重复 %1").arg(dialog.importController.resultModel.duplicateCount); tone: "neutral" }
                        StatusBadge { text: qsTr("跳过 %1").arg(dialog.importController.resultModel.skippedCount); tone: "neutral" }
                        StatusBadge { text: qsTr("失败 %1").arg(dialog.importController.resultModel.failedCount); tone: dialog.importController.resultModel.failedCount > 0 ? "danger" : "neutral" }
                        StatusBadge { visible: dialog.importController.resultModel.cancelledCount > 0; text: qsTr("取消 %1").arg(dialog.importController.resultModel.cancelledCount); tone: "warning" }
                        Item { Layout.fillWidth: true }
                    }

                    ListView {
                        id: resultList
                        objectName: "importResultList"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        model: dialog.importController.resultModel
                        clip: true
                        reuseItems: true
                        cacheBuffer: 220
                        boundsBehavior: Flickable.StopAtBounds
                        Accessible.name: qsTr("导入批次结果明细")
                        Accessible.role: Accessible.List

                        delegate: Rectangle {
                            id: resultRow
                            required property int index
                            required property var model
                            width: resultList.width
                            height: 58
                            color: index % 2 === 0 ? "transparent" : Theme.surfacePrimary
                            radius: Theme.radiusSmall
                            Accessible.name: (resultRow.model.fileName || qsTr("未知文件")) + "，" + resultRow.model.categoryLabel + "，" + resultRow.model.message
                            Accessible.role: Accessible.ListItem

                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: Theme.sm
                                anchors.rightMargin: Theme.sm
                                spacing: Theme.sm
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 1
                                    Text { Layout.fillWidth: true; text: resultRow.model.fileName; color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.body; elide: Text.ElideMiddle }
                                    Text { Layout.fillWidth: true; text: resultRow.model.message; color: Theme.textMuted; font.family: Theme.fontFamily; font.pixelSize: Theme.metadata; elide: Text.ElideRight }
                                }
                                StatusBadge { Layout.preferredWidth: 110; text: resultRow.model.categoryLabel; tone: resultRow.model.success ? "success" : resultRow.model.failure ? "danger" : "neutral" }
                            }

                            HoverHandler { id: resultMouse }

                            AppToolTip {
                                parent: resultRow
                                visible: resultMouse.hovered
                                text: (resultRow.model.fileName || qsTr("未知文件")) + "\n" + resultRow.model.message
                            }
                        }

                        ScrollIndicator.vertical: ScrollIndicator { }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Item { Layout.fillWidth: true }
                        PrimaryButton {
                            text: qsTr("完成")
                            accessibleName: qsTr("关闭导入结果")
                            onClicked: dialog.importController.cancelFlow()
                        }
                    }
                }
            }

            Item {
                ColumnLayout {
                    anchors.fill: parent
                    spacing: Theme.md
                    Item { Layout.fillHeight: true }
                    Text { Layout.fillWidth: true; text: qsTr("无法继续导入"); color: Theme.textPrimary; font.family: Theme.fontFamily; font.pixelSize: Theme.sectionTitle; font.weight: Theme.weightStrong; horizontalAlignment: Text.AlignHCenter }
                    Text { Layout.fillWidth: true; text: dialog.importController.lastMessage || qsTr("导入流程遇到未预期问题。"); color: Theme.textSecondary; font.family: Theme.fontFamily; font.pixelSize: Theme.body; wrapMode: Text.Wrap; horizontalAlignment: Text.AlignHCenter }
                    RowLayout {
                        Layout.fillWidth: true
                        Item { Layout.fillWidth: true }
                        PrimaryButton {
                            text: qsTr("关闭")
                            onClicked: dialog.importController.cancelFlow()
                        }
                        Item { Layout.fillWidth: true }
                    }
                    Item { Layout.fillHeight: true }
                }
            }
        }

        Rectangle {
            anchors.fill: parent
            visible: dialog.cancelPromptOpen || dialog.importController.exitPrompt
            color: Theme.overlay
            z: 20

            Rectangle {
                anchors.centerIn: parent
                width: Math.min(480, parent.width - Theme.lg * 2)
                height: promptColumn.implicitHeight + Theme.lg * 2
                color: Theme.surfaceElevated
                radius: Theme.radiusDialog
                border.width: 1
                border.color: Theme.borderStrong

                ColumnLayout {
                    id: promptColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.margins: Theme.lg
                    spacing: Theme.md

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.exitPrompt ? qsTr("导入任务仍在进行") : qsTr("取消当前任务？")
                        color: Theme.textPrimary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.sectionTitle
                        font.weight: Theme.weightStrong
                    }

                    Text {
                        Layout.fillWidth: true
                        text: dialog.importController.exitPrompt
                            ? qsTr("退出前会先请求取消，并等待当前不可中断的最小安全操作完成。")
                            : qsTr("已安全提交的歌曲会保留；尚未开始的项目不会导入。")
                        color: Theme.textSecondary
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.body
                        wrapMode: Text.Wrap
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Item { Layout.fillWidth: true }
                        SecondaryButton {
                            text: dialog.importController.exitPrompt ? qsTr("继续任务") : qsTr("返回")
                            onClicked: {
                                if (dialog.importController.exitPrompt)
                                    dialog.importController.continueAfterExitPrompt()
                                dialog.cancelPromptOpen = false
                            }
                        }
                        DangerButton {
                            text: dialog.importController.exitPrompt ? qsTr("取消任务并退出") : qsTr("确认取消")
                            onClicked: {
                                if (dialog.importController.exitPrompt)
                                    dialog.importController.cancelAndExit()
                                else
                                    dialog.importController.cancelFlow()
                                dialog.cancelPromptOpen = false
                            }
                        }
                    }
                }
            }
        }
    }

    Shortcut {
        sequence: "Escape"
        context: Qt.ApplicationShortcut
        enabled: dialog.opened && dialog.taskRunning && !dialog.cancelPromptOpen && !dialog.importController.exitPrompt
        onActivated: dialog.cancelPromptOpen = true
    }

    Connections {
        target: dialog.importController

        function onStateChanged() {
            if (dialog.importController.state === "idle")
                dialog.close()
            else if (!dialog.opened)
                dialog.open()
        }
    }

    onOpened: Qt.callLater(function() {
        if (importController.state === "selecting")
            chooseFilesButton.forceActiveFocus(Qt.TabFocusReason)
        else if (importController.state === "preview")
            previewList.forceActiveFocus(Qt.TabFocusReason)
    })
    onRejected: requestClose()
    onClosed: {
        cancelPromptOpen = false
        if (returnFocusTarget)
            Qt.callLater(function() { returnFocusTarget.forceActiveFocus(Qt.TabFocusReason) })
    }
}
