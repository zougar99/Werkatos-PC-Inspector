import QtQuick 2.15
import Werkatos

Rectangle {
    id: root
    property QtObject theme
    property string currentPage: "overview"
    property bool backendConnected: false
    property string backendText: ""
    property string version: "0.1.0"

    signal navigate(string page)

    color: theme.bgSoft

    Rectangle {
        anchors.right: parent.right
        width: 1
        height: parent.height
        color: theme.border
    }

    Column {
        anchors.fill: parent
        anchors.margins: 14
        spacing: 6

        Row {
            spacing: 10
            height: 46

            Rectangle {
                width: 34
                height: 34
                radius: 9
                gradient: Gradient {
                    GradientStop { position: 0.0; color: root.theme.accentBright }
                    GradientStop { position: 1.0; color: root.theme.accent }
                }

                Text {
                    anchors.centerIn: parent
                    text: "W"
                    color: "#051019"
                    font.pixelSize: 18
                    font.weight: Font.Bold
                }
            }

            Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 1

                Text {
                    text: "WERKATOS"
                    color: root.theme.text
                    font.pixelSize: 13
                    font.weight: Font.Bold
                    font.letterSpacing: 1.4
                }

                Text {
                    text: "PC Inspector"
                    color: root.theme.textFaint
                    font.pixelSize: 10
                }
            }
        }

        Rectangle {
            width: parent.width
            height: 1
            color: root.theme.border
        }

        Repeater {
            model: [
                { id: "overview", label: "Overview", icon: "gauge" },
                { id: "advisor", label: "Advisor", icon: "shield" },
                { id: "diagnostics", label: "Diagnostics", icon: "activity" },
                { id: "reports", label: "Tests & Reports", icon: "database" },
                { id: "settings", label: "Settings", icon: "shield" }
            ]

            Rectangle {
                width: parent.width
                height: 36
                radius: 9
                color: root.currentPage === modelData.id ? "#12233a" : "transparent"
                border.width: 1
                border.color: root.currentPage === modelData.id ? root.theme.borderStrong : "transparent"

                Row {
                    anchors.left: parent.left
                    anchors.leftMargin: 10
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 10

                    Icon {
                        name: modelData.icon
                        size: 16
                    }

                    Text {
                        text: modelData.label
                        color: root.currentPage === modelData.id ? root.theme.text : root.theme.textDim
                        font.pixelSize: 12
                    }
                }

                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.navigate(modelData.id)
                }
            }
        }

        Item { width: 1; height: 10 }

        Rectangle {
            width: parent.width
            height: 42
            radius: 9
            color: root.theme.surface
            border.width: 1
            border.color: root.theme.border

            Row {
                anchors.centerIn: parent
                spacing: 8

                Rectangle {
                    width: 7
                    height: 7
                    radius: 4
                    color: root.backendConnected ? root.theme.ok : root.theme.danger
                }

                Text {
                    text: root.backendText
                    color: root.theme.textDim
                    font.pixelSize: 11
                }
            }
        }

        Item {
            width: 1
            height: Math.max(0, parent.height - 260)
        }

        Text {
            text: "v" + root.version + " · Offline"
            color: root.theme.textFaint
            font.pixelSize: 10
        }
    }
}
