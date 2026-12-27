import QtQuick 2.15
import Werkatos

// Compact live metric card: icon tile, big number, meter, optional footnote.
Rectangle {
    id: root
    property QtObject theme
    property string iconName: "cpu"
    property color iconTint: theme.accentBright
    property string title: ""
    property string value: "—"
    property string unit: ""
    property real ratio: 0
    property string footnote: ""

    radius: theme.radius
    color: theme.surfaceRaised
    border.width: 1
    border.color: theme.border
    implicitHeight: 118

    Column {
        anchors.fill: parent
        anchors.margins: 14
        spacing: 8

        Row {
            spacing: 9

            Rectangle {
                width: 26
                height: 26
                radius: 7
                color: "#12233a"
                border.width: 1
                border.color: theme.border

                Icon {
                    anchors.centerIn: parent
                    name: root.iconName
                    size: 15
                }
            }

            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: root.title
                color: root.theme.textDim
                font.pixelSize: 12
            }
        }

        Row {
            spacing: 5

            Text {
                text: root.value
                color: root.theme.text
                font.pixelSize: 26
                font.weight: Font.Bold
            }

            Text {
                anchors.bottom: parent.bottom
                anchors.bottomMargin: 4
                text: root.unit
                color: root.theme.textFaint
                font.pixelSize: 11
            }
        }

        Rectangle {
            width: parent.width
            height: 4
            radius: 2
            color: "#182740"

            Rectangle {
                width: Math.max(0, Math.min(1, root.ratio)) * parent.width
                height: parent.height
                radius: 2
                gradient: Gradient {
                    GradientStop { position: 0.0; color: root.theme.accent }
                    GradientStop { position: 1.0; color: root.theme.accentCyan }
                }
            }
        }

        Text {
            width: parent.width
            text: root.footnote
            color: root.theme.textFaint
            font.pixelSize: 10
            elide: Text.ElideRight
        }
    }
}
