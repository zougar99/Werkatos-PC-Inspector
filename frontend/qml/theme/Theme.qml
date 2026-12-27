import QtQuick

// Single source of the visual language. The web dashboard uses the same tokens;
// keeping them in one object makes a re-theme a one-file change.
QtObject {
    readonly property color bg: "#060a12"
    readonly property color bgSoft: "#080e19"
    readonly property color surface: "#0b1220"
    readonly property color surfaceRaised: "#0e1727"
    readonly property color border: "#1d2a3f"
    readonly property color borderStrong: "#2a3b57"

    readonly property color text: "#e8eef9"
    readonly property color textDim: "#9aabc4"
    readonly property color textFaint: "#6b7d99"

    readonly property color accent: "#3b82f6"
    readonly property color accentBright: "#38bdf8"
    readonly property color accentCyan: "#22d3ee"

    readonly property color ok: "#22c55e"
    readonly property color warn: "#f59e0b"
    readonly property color danger: "#ef4444"

    readonly property int radius: 12
    readonly property int radiusLarge: 16
    readonly property int gutter: 16
}
