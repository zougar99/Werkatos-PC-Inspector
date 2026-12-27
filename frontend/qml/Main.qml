import QtQuick
import QtQuick.Window
import Werkatos

Window {
    id: root
    visible: true
    width: 1440
    height: 900
    minimumWidth: 1024
    minimumHeight: 680
    color: theme.bg
    title: qsTr("Werkatos PC Inspector")

    Theme { id: theme }

    property string currentPage: "overview"

    Row {
        anchors.fill: parent
        spacing: 0

        Sidebar {
            id: sidebar
            theme: theme
            width: 248
            height: parent.height
            currentPage: root.currentPage
            backendConnected: api.connected
            backendText: api.statusText
            version: api.version
            onNavigate: function (page) { root.currentPage = page }
        }

        // Main column
        Item {
            width: parent.width - sidebar.width
            height: parent.height

            Rectangle {
                id: topbar
                width: parent.width
                height: 64
                color: theme.bgSoft
                border.width: 0

                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: 1
                    color: theme.border
                }

                Column {
                    anchors.left: parent.left
                    anchors.leftMargin: 24
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2

                    Text {
                        text: root.currentPage === "overview" ? qsTr("Overview")
                            : root.currentPage === "advisor" ? qsTr("Advisor")
                            : root.currentPage === "diagnostics" ? qsTr("Diagnostics Center")
                            : root.currentPage === "reports" ? qsTr("Tests & Reports")
                            : qsTr("Settings")
                        color: theme.text
                        font.pixelSize: 16
                        font.weight: Font.DemiBold
                    }

                    Text {
                        text: qsTr("Hardware intelligence & diagnostics")
                        color: theme.textFaint
                        font.pixelSize: 11
                    }
                }

                Row {
                    anchors.right: parent.right
                    anchors.rightMargin: 20
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 10

                    StatusPill {
                        theme: theme
                        connected: api.connected
                        label: api.statusText
                    }

                    Rectangle {
                        width: 96
                        height: 30
                        radius: 8
                        color: theme.surface
                        border.width: 1
                        border.color: theme.border

                        Text {
                            anchors.centerIn: parent
                            text: qsTr("Refresh")
                            color: theme.textDim
                            font.pixelSize: 12
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: api.refresh()
                        }
                    }
                }
            }

            Loader {
                id: pageLoader
                anchors.top: topbar.bottom
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: statusbar.top

                sourceComponent: root.currentPage === "overview" ? overviewComponent
                                 : root.currentPage === "advisor" ? advisorComponent
                                 : placeholderComponent
            }

            Component {
                id: overviewComponent
                OverviewPage {
                    theme: theme
                    overview: api.overview
                    verdict: api.verdict
                    suiteBusy: api.suiteBusy
                    onRunTest: function (module, profile, allowStress, duration) {
                        api.startTest(module, profile, allowStress, duration)
                    }
                    onRunSuite: {
                        api.runSuite("standard", false)
                        api.refresh()
                    }
                }
            }

            Component {
                id: advisorComponent
                AdvisorPage {
                    theme: theme
                    advice: api.advice
                    power: api.power
                    pcie: api.pcie
                    onMeasurePower: api.measurePower()
                }
            }

            Component {
                id: placeholderComponent
                PlaceholderPage {
                    theme: theme
                    pageTitle: root.currentPage === "diagnostics" ? qsTr("Diagnostics Center")
                        : root.currentPage === "reports" ? qsTr("Tests & Reports")
                        : qsTr("Settings")
                    apiConnected: api.connected
                }
            }

            Rectangle {
                id: statusbar
                anchors.bottom: parent.bottom
                width: parent.width
                height: 30
                color: theme.bgSoft

                Rectangle {
                    anchors.top: parent.top
                    width: parent.width
                    height: 1
                    color: theme.border
                }

                Text {
                    anchors.left: parent.left
                    anchors.leftMargin: 24
                    anchors.verticalCenter: parent.verticalCenter
                    text: qsTr("Werkatos PC Inspector v") + api.version
                          + qsTr("  ·  Phase 1 — Core Architecture  ·  Private  ·  Offline-first")
                    color: theme.textFaint
                    font.pixelSize: 10
                }

                Text {
                    anchors.right: parent.right
                    anchors.rightMargin: 24
                    anchors.verticalCenter: parent.verticalCenter
                    text: qsTr("Local API · no cloud")
                    color: theme.textFaint
                    font.pixelSize: 10
                }
            }
        }
    }

    Connections {
        target: api
        function onRequestFailed(message) {
            console.warn("API error:", message)
        }
    }
}
