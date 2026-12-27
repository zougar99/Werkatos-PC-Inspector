import QtQuick 2.15

Rectangle {
    id: root
    property QtObject theme
    property bool connected: false
    property string label: ""

    width: row.implicitWidth + 22
    height: 28
    radius: 14
    color: connected ? "#0e2a1c" : "#2a1414"
    border.width: 1
    border.color: connected ? "#1c5a3b" : "#5a1c1c"

    Row {
        id: row
        anchors.centerIn: parent
        spacing: 7

        Rectangle {
            width: 7
            height: 7
            radius: 4
            anchors.verticalCenter: parent.verticalCenter
            color: root.connected ? root.theme.ok : root.theme.danger
        }

        Text {
            anchors.verticalCenter: parent.verticalCenter
            text: root.label
            color: root.connected ? "#7ee2a8" : "#f0a3a3"
            font.pixelSize: 11
        }
    }
}
