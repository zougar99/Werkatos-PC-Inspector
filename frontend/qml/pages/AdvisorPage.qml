import QtQuick 2.15
import QtQuick.Layouts
import Werkatos

// Advisor: deterministic recommendations plus the power/PCIe evidence that
// produced them.
//
// The page never computes a verdict of its own. It renders `api.advice`,
// `api.power` and `api.pcie` exactly as the backend reported them, including the
// "not measurable here" cases — a missing measurement must never look like a
// healthy one.
Flickable {
    id: root
    property QtObject theme
    property var advice: ({})
    property var power: ({})
    property var pcie: ({})

    signal measurePower()

    contentWidth: width
    contentHeight: contentColumn.height + 48
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    function items() {
        return advice && advice.items ? advice.items : []
    }

    function counts() {
        return advice && advice.counts ? advice.counts : { critical: 0, warning: 0, info: 0 }
    }

    function severityColour(severity) {
        if (severity === "critical") return theme.danger
        if (severity === "warning") return theme.warn
        return theme.textFaint
    }

    ColumnLayout {
        id: contentColumn
        x: 24
        y: 20
        width: root.width - 48
        spacing: 16

        // ---- summary -----------------------------------------------------
        Rectangle {
            Layout.fillWidth: true
            radius: theme.radiusLarge
            color: theme.surface
            border.width: 1
            border.color: theme.border
            implicitHeight: summary.implicitHeight + 36

            ColumnLayout {
                id: summary
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.margins: 18
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12

                    Icon { name: "shield"; size: 22 }

                    Text {
                        text: qsTr("Advisor")
                        color: theme.text
                        font.pixelSize: 18
                        font.weight: Font.DemiBold
                    }

                    Item { Layout.fillWidth: true }

                    // Severity counters, in the same order and colours the rule
                    // engine ranks them by.
                    Repeater {
                        model: [
                            { label: qsTr("critical"), value: root.counts().critical, tone: root.theme.danger },
                            { label: qsTr("warning"), value: root.counts().warning, tone: root.theme.warn },
                            { label: qsTr("info"), value: root.counts().info, tone: root.theme.textFaint }
                        ]

                        Rectangle {
                            width: counter.implicitWidth + 22
                            height: 26
                            radius: 13
                            color: "transparent"
                            border.width: 1
                            border.color: modelData.tone

                            Row {
                                id: counter
                                anchors.centerIn: parent
                                spacing: 6

                                Rectangle {
                                    width: 6
                                    height: 6
                                    radius: 3
                                    anchors.verticalCenter: parent.verticalCenter
                                    color: modelData.tone
                                }

                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: modelData.value + " " + modelData.label
                                    color: modelData.tone
                                    font.pixelSize: 11
                                }
                            }
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: advice && advice.headline ? advice.headline
                                                     : qsTr("Waiting for the backend…")
                    color: theme.textDim
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }

                Text {
                    Layout.fillWidth: true
                    text: qsTr("Every item is produced by a rule that compares a measured value with a "
                               + "documented threshold. Nothing is executed automatically and nothing leaves this machine.")
                    color: theme.textFaint
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
            }
        }

        // ---- recommendations ---------------------------------------------
        Repeater {
            model: root.items()

            Rectangle {
                Layout.fillWidth: true
                radius: theme.radius
                color: theme.surfaceRaised
                border.width: 1
                border.color: theme.border
                implicitHeight: itemColumn.implicitHeight + 32

                Rectangle {
                    width: 3
                    height: parent.height - 24
                    anchors.left: parent.left
                    anchors.leftMargin: 10
                    anchors.verticalCenter: parent.verticalCenter
                    radius: 2
                    color: root.severityColour(modelData.severity)
                }

                ColumnLayout {
                    id: itemColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.leftMargin: 24
                    anchors.rightMargin: 18
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10

                        Text {
                            text: modelData.title
                            color: theme.text
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }

                        Text {
                            text: String(modelData.severity).toUpperCase()
                            color: root.severityColour(modelData.severity)
                            font.pixelSize: 10
                            font.weight: Font.Bold
                            font.letterSpacing: 1
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: modelData.rationale
                        color: theme.textDim
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        visible: modelData.actions !== undefined

                        Repeater {
                            model: modelData.actions || []
                            Text {
                                text: "•  " + modelData
                                color: theme.textDim
                                font.pixelSize: 12
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: qsTr("Evidence: ") + (modelData.evidence
                              ? (modelData.evidence.component + " · " + modelData.evidence.metric + " = "
                                 + modelData.evidence.value)
                              : qsTr("none"))
                              + "   ·   " + qsTr("confidence: ") + modelData.confidence
                        color: theme.textFaint
                        font.pixelSize: 10
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }

        // ---- power and pcie ----------------------------------------------
        RowLayout {
            Layout.fillWidth: true
            spacing: 14

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 190
                radius: theme.radius
                color: theme.surface
                border.width: 1
                border.color: theme.border

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 18
                    spacing: 8

                    RowLayout {
                        Layout.fillWidth: true
                        Icon { name: "cpu"; size: 18 }
                        Text {
                            text: qsTr("Power")
                            color: theme.text
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                        }
                        Item { Layout.fillWidth: true }
                        Text {
                            text: root.power && root.power.supported ? qsTr("measured") : qsTr("not measured")
                            color: root.power && root.power.supported ? theme.ok : theme.textFaint
                            font.pixelSize: 11
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.power && root.power.supported
                              ? (root.power.package_watts !== null && root.power.package_watts !== undefined
                                 ? Number(root.power.package_watts).toFixed(2) + " W package"
                                 : qsTr("Warming up — watts need two samples in time."))
                              : (root.power && root.power.reason ? root.power.reason
                                                                 : qsTr("No power telemetry on this platform."))
                        color: theme.textDim
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }

                    Text {
                        Layout.fillWidth: true
                        text: root.power && root.power.cpu_policy && root.power.cpu_policy.governor
                              ? qsTr("Governor: ") + root.power.cpu_policy.governor
                              : qsTr("Governor: not exposed")
                        color: theme.textFaint
                        font.pixelSize: 11
                    }

                    Item { Layout.fillHeight: true }

                    Rectangle {
                        width: 150
                        height: 30
                        radius: 8
                        color: "#12233a"
                        border.width: 1
                        border.color: theme.borderStrong

                        Text {
                            anchors.centerIn: parent
                            text: qsTr("Measure power")
                            color: theme.text
                            font.pixelSize: 11
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.measurePower()
                        }
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 190
                radius: theme.radius
                color: theme.surface
                border.width: 1
                border.color: theme.border

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 18
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        Icon { name: "activity"; size: 18 }
                        Text {
                            text: qsTr("PCIe links")
                            color: theme.text
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                        }
                        Item { Layout.fillWidth: true }
                        Text {
                            text: root.pcie && root.pcie.supported
                                  ? (root.pcie.device_count + qsTr(" links"))
                                  : qsTr("none exposed")
                            color: root.pcie && root.pcie.supported ? theme.ok : theme.textFaint
                            font.pixelSize: 11
                        }
                    }

                    Repeater {
                        model: root.pcie && root.pcie.supported ? (root.pcie.devices || []).slice(0, 4) : []

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8

                            Text {
                                text: modelData.bdf
                                color: theme.textDim
                                font.pixelSize: 11
                                Layout.preferredWidth: 110
                                elide: Text.ElideRight
                            }

                            Text {
                                text: (modelData.current_link_speed || "?") + "  x" + modelData.current_link_width
                                color: modelData.width_downgraded ? theme.warn : theme.text
                                font.pixelSize: 11
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                            }

                            Text {
                                text: modelData.width_downgraded ? qsTr("narrowed") : qsTr("full")
                                color: modelData.width_downgraded ? theme.warn : theme.textFaint
                                font.pixelSize: 10
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: !(root.pcie && root.pcie.supported)
                        text: root.pcie && root.pcie.reason ? root.pcie.reason
                                                            : qsTr("This machine exposes no PCI topology.")
                        color: theme.textFaint
                        font.pixelSize: 11
                        wrapMode: Text.WordWrap
                    }

                    Item { Layout.fillHeight: true }
                }
            }
        }
    }
}
