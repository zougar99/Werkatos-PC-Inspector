#include "ApiClient.hpp"

#include <QJsonDocument>
#include <QJsonObject>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QNetworkRequest>
#include <QTimer>
#include <QUrl>

ApiClient::ApiClient(QObject *parent)
    : QObject(parent)
    , m_network(new QNetworkAccessManager(this))
{
    // A steady refresh keeps the dashboard live without a second transport. The
    // shipped frontend uses the SSE stream; polling is the portable fallback.
    auto *timer = new QTimer(this);
    timer->setInterval(4000);
    connect(timer, &QTimer::timeout, this, [this] {
        if (m_connected) {
            refresh();
        } else {
            refresh();  // keeps retrying a backend that was down
        }
    });
    timer->start();

    refresh();
}

void ApiClient::setConnected(bool connected, const QString &status)
{
    if (m_connected != connected) {
        m_connected = connected;
        emit connectedChanged();
    }
    if (m_statusText != status) {
        m_statusText = status;
        emit statusTextChanged();
    }
}

void ApiClient::get(const QString &path, std::function<void(const QJsonObject &)> handler)
{
    QNetworkRequest request(QUrl(m_baseUrl + path));
    request.setHeader(QNetworkRequest::ContentTypeHeader, QStringLiteral("application/json"));
    auto *reply = m_network->get(request);

    connect(reply, &QNetworkReply::finished, this, [this, reply, handler, wasSuite] {
        reply->deleteLater();
        const QByteArray body = reply->readAll();

        if (reply->error() != QNetworkReply::NoError) {
            setConnected(false, QStringLiteral("Backend unreachable"));
            emit requestFailed(reply->errorString());
            return;
        }

        QJsonParseError parseError{};
        const QJsonDocument document = QJsonDocument::fromJson(body, &parseError);
        if (parseError.error != QJsonParseError::NoError || !document.isObject()) {
            setConnected(false, QStringLiteral("Invalid response"));
            emit requestFailed(parseError.errorString());
            return;
        }

        setConnected(true, QStringLiteral("Backend connected"));
        handler(document.object());
    });
}

void ApiClient::post(const QString &path, const QJsonObject &body,
                     std::function<void(const QJsonObject &)> handler)
{
    const bool wasSuite = path.endsWith(QStringLiteral("/tests/suite"));
    QNetworkRequest request(QUrl(m_baseUrl + path));
    request.setHeader(QNetworkRequest::ContentTypeHeader, QStringLiteral("application/json"));
    auto *reply = m_network->post(request, QJsonDocument(body).toJson(QJsonDocument::Compact));

    connect(reply, &QNetworkReply::finished, this, [this, reply, handler, wasSuite] {
        reply->deleteLater();
        const QByteArray payload = reply->readAll();

        QJsonParseError parseError{};
        const QJsonDocument document = QJsonDocument::fromJson(payload, &parseError);

        if (reply->error() != QNetworkReply::NoError) {
            // The backend answers refusals with an error envelope; surface the
            // reason rather than a bare HTTP code.
            QString message = reply->errorString();
            if (document.isObject()) {
                const QJsonObject error = document.object().value("error").toObject();
                if (!error.value("message").toString().isEmpty()) {
                    message = error.value("message").toString();
                }
            }
            if (wasSuite) {
                setSuiteBusy(false);
            }
            emit requestFailed(message);
            return;
        }

        if (document.isObject()) {
            handler(document.object());
        } else if (wasSuite) {
            setSuiteBusy(false);
            emit requestFailed(QStringLiteral("The backend returned an unexpected response."));
        }
    });
}

void ApiClient::refresh()
{
    get(QStringLiteral("/system/overview"), [this](const QJsonObject &payload) {
        m_overview = payload.toVariantMap();
        emit overviewChanged();
        refreshVerdict();
        refreshAdvice();
        refreshTopology();
    });
}


void ApiClient::refreshAdvice()
{
    get(QStringLiteral("/advice"), [this](const QJsonObject &payload) {
        const QVariantMap advice = payload.toVariantMap();
        if (advice != m_advice) {
            m_advice = advice;
            emit adviceChanged();
        }
    });
}

void ApiClient::refreshTopology()
{
    get(QStringLiteral("/system/power"), [this](const QJsonObject &payload) {
        const QVariantMap power = payload.toVariantMap();
        if (power != m_power) {
            m_power = power;
            emit powerChanged();
        }
    });

    get(QStringLiteral("/system/pcie"), [this](const QJsonObject &payload) {
        const QVariantMap pcie = payload.toVariantMap();
        if (pcie != m_pcie) {
            m_pcie = pcie;
            emit pcieChanged();
        }
    });
}

void ApiClient::measurePower()
{
    // An explicit measurement costs a few hundred milliseconds, so it is never
    // part of the polling loop.
    post(QStringLiteral("/system/power/measure"), QJsonObject(), [this](const QJsonObject &payload) {
        QVariantMap power = m_power;
        const QVariantMap plateau = payload.toVariantMap();
        power.insert(QStringLiteral("last_measurement"), plateau);
        m_power = power;
        emit powerChanged();
    });
}

void ApiClient::refreshVerdict()
{
    get(QStringLiteral("/health/verdict"), [this](const QJsonObject &payload) {
        m_verdict = payload.toVariantMap();
        emit verdictChanged();
    });

    get(QStringLiteral("/health"), [this](const QJsonObject &payload) {
        const QString version = payload.value("version").toString();
        if (!version.isEmpty() && version != m_version) {
            m_version = version;
            emit versionChanged();
        }
    });
}

void ApiClient::setSuiteBusy(bool busy)
{
    if (m_suiteBusy == busy) {
        return;
    }
    m_suiteBusy = busy;
    emit suiteBusyChanged();
}

void ApiClient::runSuite(const QString &profile, bool onlyMissing)
{
    setSuiteBusy(true);

    QJsonObject body;
    body.insert(QStringLiteral("profile"), profile);
    body.insert(QStringLiteral("only_missing"), onlyMissing);
    body.insert(QStringLiteral("options"), QJsonObject());

    post(QStringLiteral("/tests/suite"), body, [this](const QJsonObject &payload) {
        setSuiteBusy(false);
        const int queued = payload.value(QStringLiteral("queued_count")).toInt();
        const int skipped = payload.value(QStringLiteral("skipped_count")).toInt();
        emit suiteQueued(queued, skipped,
                         payload.value(QStringLiteral("message")).toString());
        refreshVerdict();
    });
}

void ApiClient::startTest(const QString &module, const QString &profile,
                          bool allowStress, int durationSeconds)
{
    QJsonObject body;
    body.insert(QStringLiteral("module"), module);
    body.insert(QStringLiteral("profile"), profile);
    body.insert(QStringLiteral("allow_stress"), allowStress);
    if (durationSeconds > 0) {
        body.insert(QStringLiteral("duration_seconds"), durationSeconds);
    }

    post(QStringLiteral("/tests"), body, [this, module](const QJsonObject &payload) {
        emit testAccepted(payload.value("id").toString(), module);
    });
}
