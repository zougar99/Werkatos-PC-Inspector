cmake_minimum_required(VERSION 3.21)

project(werkatos-frontend VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 REQUIRED COMPONENTS Core Gui Quick Network Svg)
qt_standard_project_setup()

qt_add_executable(werkatos-frontend
    src/main.cpp
    src/services/ApiClient.cpp
    src/services/ApiClient.hpp
)

# Icons live next to the QML so the web dashboard and the native shell use the
# same artwork. Attached to the executable target because qt_add_resources
# requires an existing target.
qt_add_resources(werkatos-frontend "werkatos_assets"
    PREFIX "/assets"
    FILES
        assets/icons/cpu.svg
        assets/icons/memory.svg
        assets/icons/storage.svg
        assets/icons/network.svg
        assets/icons/cooling.svg
        assets/icons/shield.svg
        assets/icons/gauge.svg
        assets/icons/activity.svg
        assets/icons/database.svg
)

qt_add_qml_module(werkatos-frontend
    URI Werkatos
    VERSION 1.0
    QML_FILES
        qml/Main.qml
        qml/theme/Theme.qml
        qml/components/Icon.qml
        qml/components/Sidebar.qml
        qml/components/StatCard.qml
        qml/components/StatusPill.qml
        qml/components/SectionHeader.qml
        qml/components/VerdictBanner.qml
        qml/pages/OverviewPage.qml
        qml/pages/AdvisorPage.qml
        qml/pages/PlaceholderPage.qml
)

target_link_libraries(werkatos-frontend PRIVATE
    Qt6::Core
    Qt6::Gui
    Qt6::Quick
    Qt6::Network
    Qt6::Svg
)

install(TARGETS werkatos-frontend
    BUNDLE DESTINATION .
    RUNTIME DESTINATION bin
)
