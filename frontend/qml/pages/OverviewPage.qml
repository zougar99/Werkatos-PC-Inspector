import QtQuick 2.15
import QtQuick.Layouts
import Werkatos

// Native Overview: verdict banner, live metric strip, component evidence.
// Every figure comes from `api.overview` / `api.verdict` — the QML layer does no
// hardware access of its own.
Flickable {
    id: root
    property QtObject theme
    property var overview: ({})
    property var verdict: ({})

    property bool suiteBusy: false

    signal runTest(string module, string profile, bool allowStress, int duration)
    signal runSuite()

    contentWidth: width
    contentHeight: contentColumn.height + 48
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    function pick(key, fallback) {
        return overview[key] !== undefined && overview[key] !== null ? overview[key] : fallback
    }

    ColumnLayout {
        id: contentColumn
        x: 24
        y: 20
        width: root.width - 48
        spacing: 16

        VerdictBanner {
            Layout.fillWidth: true
            theme: root.theme
            verdict: root.verdict
            busy: root.suiteBusy
            onRunAll: root.runSuite()
        }

        // ---- live metrics ------------------------------------------------
        RowLayout {
            Layout.fillWidth: true
            spacing: 14

            StatCard {
                Layout.fillWidth: true
                theme: root.theme
                iconName: "cpu"
                title: qsTr("CPU load")
                value: root.pick("cpu", {}).usage_percent !== undefined && root.pick("cpu", {}).usage_percent !== null
                       ? Number(root.pick("cpu", {}).usage_percent).toFixed(1) : "—"
                unit: "%"
                ratio: (root.pick("cpu", {}).usage_percent || 0) / 100
                footnote: (root.pick("cpu", {}).model || qsTr("CPU not reported"))
                          + (root.pick("cpu", {}).current_mhz ? "  ·  "
                             + root.pick("cpu", {}).current_mhz + " MHz" : "")
            }

            StatCard {
                Layout.fillWidth: true
                theme: root.theme
                iconName: "memory"
                title: qsTr("Memory")
                value: root.pick("memory", {}).usage_percent !== undefined && root.pick("memory", {}).usage_percent !== null
                       ? Number(root.pick("memory", {}).usage_percent).toFixed(1) : "—"
                unit: "% used"
                ratio: (root.pick("memory", {}).usage_percent || 0) / 100
                footnote: (root.pick("memory", {}).total_bytes
                           ? (root.pick("memory", {}).total_bytes / 1073741824).toFixed(1) + " GiB total"
                           : qsTr("total unavailable"))
            }

            StatCard {
                Layout.fillWidth: true
                theme: root.theme
                iconName: "cooling"
                title: qsTr("Temperature")
                value: root.pick("sensors", {}).hottest_celsius !== undefined
                       && root.pick("sensors", {}).hottest_celsius !== null
                       ? Number(root.pick("sensors", {}).hottest_celsius).toFixed(1) : "—"
                unit: "°C"
                ratio: Math.min(1, (root.pick("sensors", {}).hottest_celsius || 0) / 100)
                footnote: root.pick("sensors", {}).supported
                          ? (root.pick("sensors", {}).hottest_label || qsTr("hottest sensor"))
                          : qsTr("No sensor exposed by this machine")
            }

            StatCard {
                Layout.fillWidth: true
                theme: root.theme
                iconName: "network"
                title: qsTr("Network")
                value: root.pick("network_rates", {}).rx_bps !== undefined
                       && root.pick("network_rates", {}).rx_bps !== null
                       ? (root.pick("network_rates", {}).rx_bps / 1024).toFixed(1) : "—"
                unit: "KB/s down"
                ratio: 0.35
                footnote: root.pick("network", {}).interfaces_up !== undefined
                          ? root.pick("network", {}).interfaces_up + qsTr(" interface(s) up")
                          : qsTr("no interface reported")
            }
        }

        SectionHeader {
            Layout.fillWidth: true
            theme: root.theme
            title: qsTr("Component health")
            hint: qsTr("OK only after a real test passes — detection alone never counts")
        }

        GridLayout {
            Layout.fillWidth: true
            columns: root.width > 1150 ? 3 : 2
            columnSpacing: 12
            rowSpacing: 12

            Repeater {
                model: root.verdict.components !== undefined ? root.verdict.components : []

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 132
                    radius: root.theme.radius
                    color: root.theme.surfaceRaised
                    border.width: 1
                    border.color: root.theme.border

                    readonly property string status: modelData.status !== undefined ? modelData.status : "not_supported"
                    readonly property color statusColor: status === "ok" ? root.theme.ok
                                                        : status === "attention" ? root.theme.warn
                                                        : status === "fail" ? root.theme.danger
                                                        : root.theme.textFaint
                    readonly property string iconName: {
                        switch (modelData.component) {
                        case "cpu": return "cpu"
                        case "memory": return "memory"
                        case "storage": return "storage"
                        case "network": return "network"
                        case "cooling": return "cooling"
                        default: return "gauge"
                        }
                    }

                    Column {
                        anchors.fill: parent
                        anchors.margins: 14
                        spacing: 6

                        Row {
                            spacing: 8
                            width: parent.width

                            Icon {
                                name: parent.parent.iconName
                                size: 16
                            }

                            Text {
                                text: modelData.label !== undefined ? modelData.label : ""
                                color: root.theme.text
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }

                            Item { width: parent.width - 160; height: 1 }

                            Rectangle {
                                width: 78
                                height: 20
                                radius: 10
                                color: "#101d30"
                                border.width: 1
                                border.color: statusColor

                                Text {
                                    anchors.centerIn: parent
                                    text: modelData.status_label !== undefined ? modelData.status_label : status
                                    color: statusColor
                                    font.pixelSize: 9
                                }
                            }
                        }

                        Text {
                            width: parent.width
                            text: modelData.last_test !== undefined && modelData.last_test !== null
                                  ? qsTr("Last test ") + (modelData.last_test.profile || "")
                                    + " · " + (modelData.last_test.checks_passed || 0) + "/"
                                    + (modelData.last_test.checks_total || 0) + qsTr(" checks")
                                  : (modelData.supported ? qsTr("No test evidence yet")
                                                         : qsTr("No evidence source on this machine"))
                            color: root.theme.textFaint
                            font.pixelSize: 10
                            elide: Text.ElideRight
                        }

                        Text {
                            width: parent.width
                            text: modelData.summary !== undefined ? modelData.summary : ""
                            color: root.theme.textDim
                            font.pixelSize: 11
                            wrapMode: Text.WordWrap
                            maximumLineCount: 2
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }

        SectionHeader {
            Layout.fillWidth: true
            theme: root.theme
            title: qsTr("Quick actions")
            hint: qsTr("Tests run one at a time; the backend enforces the safety policy")
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            Repeater {
                model: [
                    { module: "cpu", label: "Test CPU" },
                    { module: "memory", label: "Test Memory" },
                    { module: "storage", label: "Test Storage" },
                    { module: "network", label: "Test Network" }
                ]

                Rectangle {
                    width: 130
                    height: 34
                    radius: 8
                    color: "#12233a"
                    border.width: 1
                    border.color: root.theme.borderStrong

                    Text {
                        anchors.centerIn: parent
                        text: modelData.label
                        color: root.theme.text
                        font.pixelSize: 11
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.runTest(modelData.module, "standard", false, 0)
                    }
                }
            }

            Item { Layout.fillWidth: true }
        }
    }
}
