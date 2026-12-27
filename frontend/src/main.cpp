// Werkatos PC Inspector — native frontend entry point.
//
// Qt 6 / QML on purpose: a native, GPU-composited shell with no browser engine
// on the live image. The application talks to the local API only.

#include <QGuiApplication>
#include <QQmlApplicationEngine>
#include <QQmlContext>
#include <QQuickStyle>
#include <QSurfaceFormat>

#include "services/ApiClient.hpp"

int main(int argc, char *argv[])
{
    QGuiApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("Werkatos PC Inspector"));
    app.setOrganizationName(QStringLiteral("Werkatos"));
    app.setApplicationVersion(QStringLiteral("0.1.0"));

    QSurfaceFormat format;
    format.setSamples(4);
    QSurfaceFormat::setDefaultFormat(format);

    ApiClient api;
    // Allow the API location to differ in development without a rebuild.
    const QByteArray baseUrl = qgetenv("WERKATOS_API");
    if (!baseUrl.isEmpty()) {
        api.setBaseUrl(QString::fromUtf8(baseUrl));
    }

    QQmlApplicationEngine engine;
    engine.rootContext()->setContextProperty(QStringLiteral("api"), &api);

    const QUrl url(QStringLiteral("qrc:/qt/qml/Werkatos/qml/Main.qml"));
    QObject::connect(
        &engine, &QQmlApplicationEngine::objectCreated, &app,
        [url](QObject *object, const QUrl &objectUrl) {
            if (!object && url == objectUrl) {
                qCritical("Failed to load the Werkatos shell: %s", qPrintable(objectUrl.toString()));
                QCoreApplication::exit(1);
            }
        },
        Qt::QueuedConnection);

    engine.load(url);

    if (engine.rootObjects().isEmpty()) {
        return 1;
    }
    return app.exec();
}
