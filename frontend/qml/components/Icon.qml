import QtQuick 2.15

// Resource-backed icon. Kept as a component so the icon size/styling is one
// decision rather than scattered width/height pairs.
Item {
    id: root
    property string name: "cpu"
    property int size: 18
    property color tint: "transparent"

    width: size
    height: size
    implicitWidth: size
    implicitHeight: size

    Image {
        anchors.fill: parent
        source: "qrc:/assets/icons/" + root.name + ".svg"
        fillMode: Image.PreserveAspectFit
        smooth: true
        opacity: 0.95
    }
}
