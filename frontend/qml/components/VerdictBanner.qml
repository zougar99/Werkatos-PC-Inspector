import QtQuick 2.15
import Werkatos

// The product's headline answer: is this machine healthy? Driven entirely by the
// backend verdict, which only reports OK when a real test passed.
//
// The banner also carries the call to action. A verdict of "Not Fully Tested" is
// not a dead end: the backend says which components still lack evidence and this
// button queues all of them in one request.
Rectangle {
    id: root
    property QtObject theme
    property var verdict: ({})
    property bool busy: false

    property string state: verdict.state !== undefined ? verdict.state : "not_fully_tested"
    property string headline: verdict.headline !== undefined ? verdict.headline : qsTr("Waiting for the backend")
    property string detail: verdict.detail !== undefined ? verdict.detail : ""
    property string nextAction: verdict.next_action !== undefined ? verdict.next_action : ""
    property real coverage: verdict.coverage_percent !== undefined ? verdict.coverage_percent : 0
    property var counts: verdict.counts !== undefined ? verdict.counts : ({})

    signal runAll()

    property color stateColor: state === "no_problems_detected" ? theme.ok
                               : state === "problem_found" ? theme.danger
                               : state === "attention_needed" ? theme.warn
                               : theme.textDim

    radius: theme.radiusLarge
    color: theme.surfaceRaised
    border.width: 1
    border.color: theme.borderStrong
    implicitHeight: Math.max(192, textColumn.implicitHeight + 40)

    Row {
        id: bannerRow
        anchors.fill: parent
        anchors.margins: 20
        spacing: 24

        Column {
            id: textColumn
            width: parent.width - actions.width - 24
            spacing: 7

            Text {
                text: qsTr("SYSTEM HEALTH VERDICT")
                color: root.theme.textFaint
                font.pixelSize: 10
                font.letterSpacing: 1.6
                font.weight: Font.DemiBold
            }

            Row {
                spacing: 10

                Rectangle {
                    width: 10
                    height: 10
                    radius: 5
                    anchors.verticalCenter: parent.verticalCenter
                    color: root.stateColor
                }

                Text {
                    text: root.headline
                    color: root.theme.text
                    font.pixelSize: 24
                    font.weight: Font.Bold
                }
            }

            Text {
                width: parent.width
                text: root.detail
                color: root.theme.textDim
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            // What to do next, in the backend's own words.
            Text {
                width: parent.width
                visible: root.nextAction !== ""
                text: root.nextAction
                color: root.theme.textFaint
                font.pixelSize: 11
                wrapMode: Text.WordWrap
            }

            Row {
                spacing: 7

                Repeater {
                    model: [
                        { label: "Verified", value: root.counts.ok !== undefined ? root.counts.ok : 0 },
                        { label: "Attention", value: root.counts.attention !== undefined ? root.counts.attention : 0 },
                        { label: "Failed", value: root.counts.fail !== undefined ? root.counts.fail : 0 },
                        { label: "Untested", value: root.counts.not_tested !== undefined ? root.counts.not_tested : 0 },
                        { label: "Not supported", value: root.counts.not_supported !== undefined ? root.counts.not_supported : 0 }
                    ]

                    Rectangle {
                        height: 20
                        width: chipText.implicitWidth + 16
                        radius: 6
                        color: "#101d30"
                        border.width: 1
                        border.color: root.theme.border

                        Text {
                            id: chipText
                            anchors.centerIn: parent
                            text: modelData.label + " " + modelData.value
                            color: root.theme.textDim
                            font.pixelSize: 10
                        }
                    }
                }
            }
        }

        Column {
            id: actions
            width: 132
            y: (bannerRow.height - height) / 2
            spacing: 12

            // Coverage gauge: verified testable components over testable components.
            Item {
                id: gauge
                width: 108
                height: 108
                anchors.horizontalCenter: parent.horizontalCenter

                Canvas {
                    id: gaugeCanvas
                    anchors.fill: parent
                    Connections {
                        target: root
                        function onCoverageChanged() { gaugeCanvas.requestPaint() }
                    }
                    onPaint: {
                        var context = getContext("2d")
                        context.reset()
                        var centerX = width / 2
                        var centerY = height / 2
                        var radius = Math.min(centerX, centerY) - 6
                        var start = -Math.PI / 2

                        context.lineWidth = 8
                        context.strokeStyle = "#1b2a42"
                        context.beginPath()
                        context.arc(centerX, centerY, radius, start, start + Math.PI * 2)
                        context.stroke()

                        if (root.coverage > 0) {
                            context.strokeStyle = "#38bdf8"
                            context.lineCap = "round"
                            context.beginPath()
                            context.arc(centerX, centerY, radius, start,
                                        start + Math.PI * 2 * (root.coverage / 100))
                            context.stroke()
                        }
                    }
                }

                Column {
                    anchors.centerIn: parent
                    spacing: 0

                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: Math.round(root.coverage) + "%"
                        color: root.theme.text
                        font.pixelSize: 20
                        font.weight: Font.Bold
                    }

                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        text: qsTr("VERIFIED")
                        color: root.theme.textFaint
                        font.pixelSize: 8
                        font.letterSpacing: 1.2
                    }
                }
            }

            Rectangle {
                width: parent.width
                height: 30
                radius: 8
                anchors.horizontalCenter: parent.horizontalCenter
                color: runMouse.containsPress ? "#2563eb" : root.theme.accent
                opacity: root.busy ? 0.5 : 1

                Text {
                    anchors.centerIn: parent
                    text: root.busy
                          ? qsTr("Queueing…")
                          : (root.coverage >= 100 ? qsTr("Re-run diagnostic") : qsTr("Run full diagnostic"))
                    color: "#ffffff"
                    font.pixelSize: 11
                    font.weight: Font.DemiBold
                }

                MouseArea {
                    id: runMouse
                    anchors.fill: parent
                    enabled: !root.busy
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.runAll()
                }
            }
        }
    }
}
