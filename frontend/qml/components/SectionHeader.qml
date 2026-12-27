import QtQuick 2.15

// Section heading with an optional explanatory hint on the right.
Item {
    id: root
    property QtObject theme
    property string title: ""
    property string hint: ""
    height: 22

    Text {
        id: titleText
        anchors.left: parent.left
        anchors.baseline: parent.bottom
        text: root.title
        color: root.theme.text
        font.pixelSize: 13
        font.weight: Font.DemiBold
    }

    Text {
        anchors.right: parent.right
        anchors.baseline: parent.bottom
        text: root.hint
        color: root.theme.textFaint
        font.pixelSize: 11
    }
}
