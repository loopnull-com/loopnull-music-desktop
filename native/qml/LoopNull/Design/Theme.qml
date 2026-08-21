pragma Singleton

import QtQuick

QtObject {
    id: theme

    // 25.10A ships and validates the dark mapping. The semantic indirection is
    // intentionally retained so a later light mapping does not change callers.
    property bool darkMode: true
    property bool reducedMotion: false

    readonly property color windowBackground: darkMode ? "#0C0D0F" : "#F4F1EA"
    readonly property color navigationBackground: darkMode ? "#111216" : "#E9E5DD"
    readonly property color surfacePrimary: darkMode ? "#15171B" : "#FFFFFF"
    readonly property color surfaceSecondary: darkMode ? "#1B1E23" : "#F7F4EE"
    readonly property color surfaceElevated: darkMode ? "#24272E" : "#FFFFFF"
    readonly property color surfaceHover: darkMode ? "#252932" : "#EEE9DF"
    readonly property color surfacePressed: darkMode ? "#303641" : "#E2DACE"
    readonly property color surfaceSelected: darkMode ? "#362D20" : "#FFF0CF"
    readonly property color borderSubtle: darkMode ? "#2B2F36" : "#DED8CE"
    readonly property color borderStrong: darkMode ? "#4B515E" : "#AFA79A"
    readonly property color textPrimary: darkMode ? "#F5F1E8" : "#202124"
    readonly property color textSecondary: darkMode ? "#B7BAC3" : "#60646B"
    readonly property color textMuted: darkMode ? "#858B97" : "#73777F"
    readonly property color textDisabled: darkMode ? "#5F646E" : "#96999E"
    readonly property color accent: "#E3A650"
    readonly property color accentHover: "#F0B65E"
    readonly property color accentPressed: "#C88B35"
    readonly property color accentText: "#18120A"
    readonly property color focusRing: darkMode ? "#F4C778" : "#8A5A00"
    readonly property color danger: darkMode ? "#F07870" : "#B3261E"
    readonly property color warning: darkMode ? "#E0A247" : "#8A4F00"
    readonly property color success: darkMode ? "#72BE8C" : "#216E39"
    readonly property color overlay: darkMode ? "#B3000000" : "#8F000000"

    readonly property var fontFallbackChain: ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI Variable Text", "Segoe UI", "Arial", "sans-serif"]
    readonly property string fontFamily: {
        const available = Qt.fontFamilies();
        for (let index = 0; index < fontFallbackChain.length; ++index) {
            if (available.indexOf(fontFallbackChain[index]) >= 0)
                return fontFallbackChain[index];
        }
        return "Segoe UI";
    }
    readonly property string numericFontFamily: fontFamily
    readonly property int weightRegular: Font.Normal
    readonly property int weightStrong: Font.DemiBold
    readonly property int weightDisplay: Font.Bold
    readonly property int display: 30
    readonly property int pageTitle: 24
    readonly property int sectionTitle: 17
    readonly property int body: 14
    readonly property int bodyStrong: 14
    readonly property int caption: 12
    readonly property int metadata: 12
    readonly property int control: 13
    readonly property int overline: 10
    readonly property int lineHeightDisplay: 38
    readonly property int lineHeightPageTitle: 32
    readonly property int lineHeightSectionTitle: 24
    readonly property int lineHeightBody: 20
    readonly property int lineHeightCaption: 16

    readonly property int xxs: 4
    readonly property int xs: 8
    readonly property int sm: 12
    readonly property int md: 16
    readonly property int lg: 24
    readonly property int xl: 32
    readonly property int xxl: 48

    readonly property int radiusSmall: 4
    readonly property int radiusControl: 6
    readonly property int radiusPanel: 10
    readonly property int radiusDialog: 12
    readonly property int radiusPill: 999

    readonly property int navigationWidth: 216
    readonly property int navigationCollapsedWidth: 64
    readonly property int topBarHeight: 64
    readonly property int compactTopBarHeight: 56
    readonly property int playerBarHeight: 96
    readonly property int compactPlayerBarHeight: 88
    readonly property int listRowHeight: 56
    readonly property int buttonHeight: 36
    readonly property int iconButtonSize: 40
    readonly property int iconSmall: 16
    readonly property int iconMedium: 20
    readonly property int iconLarge: 24
    readonly property int coverRow: 40
    readonly property int coverCard: 128
    readonly property int queuePanelWidth: 360
    readonly property int queuePanelCompactWidth: 340
    readonly property int queuePanelMinWidth: 320
    readonly property int queuePanelMaxWidth: 420
    readonly property int minimumTarget: 44
    readonly property int navigationCollapseBreakpoint: 1120
    readonly property int queuePushBreakpoint: 1440

    readonly property int motionFast: reducedMotion ? 0 : 100
    readonly property int motionNormal: reducedMotion ? 0 : 180
    readonly property int motionSlow: reducedMotion ? 0 : 260
    readonly property int standardEasing: Easing.OutCubic

    readonly property int layerContent: 0
    readonly property int layerFloating: 100
    readonly property int layerMenu: 200
    readonly property int layerDialog: 300
    readonly property int layerToast: 400
    readonly property int layerOverlay: 500
    readonly property int layerFocus: 600
}
