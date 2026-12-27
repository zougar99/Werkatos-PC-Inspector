import QtQuick 2.15
import Werkatos

// Honest placeholder: this page is not ported yet, and it says so instead of
// showing invented data.
Item {
    property QtObject theme
    property string pageTitle: ""
    property bool apiConnected: false

    Column {
        anchors.centerIn: parent
        spacing: 10

        Icon {
            anchors.horizontalCenter: parent.horizontalCenter
            name: "database"
            size: 34
        }

        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: pageTitle
            color: theme.text
            font.pixelSize: 18
            font.weight: Font.DemiBold
        }

        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            width: 460
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            text: qsTr("This view is available in the reference dashboard and is being ported to the native shell. "
                       + "It is shown here as not implemented rather than filled with sample values.")
            color: theme.textFaint
            font.pixelSize: 12
        }
    }
}
