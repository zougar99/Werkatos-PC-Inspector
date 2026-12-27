#pragma once

#include <QJsonObject>
#include <QObject>
#include <QString>
#include <QVariantMap>

#include <functional>

class QNetworkAccessManager;
class QNetworkReply;

/**
 * Client for the local Werkatos API.
 *
 * The UI never talks to hardware directly. Every value it displays arrives from
 * this object, which means the frontend has no privilege beyond making HTTP
 * requests to loopback — the security boundary from ADR-0004.
 */
class ApiClient : public QObject
{
    Q_OBJECT
    Q_PROPERTY(bool connected READ connected NOTIFY connectedChanged)
    Q_PROPERTY(QString statusText READ statusText NOTIFY statusTextChanged)
    Q_PROPERTY(QVariantMap overview READ overview NOTIFY overviewChanged)
    Q_PROPERTY(QVariantMap verdict READ verdict NOTIFY verdictChanged)
    Q_PROPERTY(QVariantMap advice READ advice NOTIFY adviceChanged)
    Q_PROPERTY(QVariantMap power READ power NOTIFY powerChanged)
    Q_PROPERTY(QVariantMap pcie READ pcie NOTIFY pcieChanged)
    Q_PROPERTY(QString version READ version NOTIFY versionChanged)
    Q_PROPERTY(bool suiteBusy READ suiteBusy NOTIFY suiteBusyChanged)

public:
    explicit ApiClient(QObject *parent = nullptr);

    bool connected() const { return m_connected; }
    QString statusText() const { return m_statusText; }
    QVariantMap overview() const { return m_overview; }
    QVariantMap verdict() const { return m_verdict; }
    QVariantMap advice() const { return m_advice; }
    QVariantMap power() const { return m_power; }
    QVariantMap pcie() const { return m_pcie; }
    QString version() const { return m_version; }
    bool suiteBusy() const { return m_suiteBusy; }

    void setBaseUrl(const QString &url) { m_baseUrl = url; }

    Q_INVOKABLE void refresh();
    Q_INVOKABLE void refreshVerdict();
    Q_INVOKABLE void refreshAdvice();
    Q_INVOKABLE void refreshTopology();
    Q_INVOKABLE void measurePower();
    Q_INVOKABLE void startTest(const QString &module, const QString &profile,
                               bool allowStress, int durationSeconds);
    // One request for the whole diagnostic. The backend decides what is
    // testable, so the UI never guesses (and never queues nothing).
    Q_INVOKABLE void runSuite(const QString &profile = QStringLiteral("standard"),
                              bool onlyMissing = false);

signals:
    void connectedChanged();
    void statusTextChanged();
    void overviewChanged();
    void verdictChanged();
    void adviceChanged();
    void powerChanged();
    void pcieChanged();
    void versionChanged();
    void testAccepted(const QString &sessionId, const QString &module);
    void suiteQueued(int queuedCount, int skippedCount, const QString &message);
    void suiteBusyChanged();
    void requestFailed(const QString &message);

private:
    void get(const QString &path, std::function<void(const QJsonObject &)> handler);
    void post(const QString &path, const QJsonObject &body,
              std::function<void(const QJsonObject &)> handler);
    void setConnected(bool connected, const QString &status);
    void setSuiteBusy(bool busy);

    QNetworkAccessManager *m_network = nullptr;
    QString m_baseUrl = QStringLiteral("http://127.0.0.1:8765/api/v1");
    QString m_statusText = QStringLiteral("Connecting…");
    QString m_version = QStringLiteral("0.1.0");
    QVariantMap m_overview;
    QVariantMap m_verdict;
    QVariantMap m_advice;
    QVariantMap m_power;
    QVariantMap m_pcie;
    bool m_connected = false;
    bool m_suiteBusy = false;
};
