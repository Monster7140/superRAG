#ifndef API_H
#define API_H

#include <QJsonArray>
#include <QJsonObject>
#include <QJsonValue>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QPointer>
#include <functional>

// Talks to the local SuperRAG server. Callbacks run only while their owner exists.
class Api : public QObject {
    Q_OBJECT
public:
    typedef std::function<void(const QJsonValue &)> Done;
    typedef std::function<void(const QString &)> Fail;

    explicit Api(QObject *parent = nullptr);
    void setBase(const QUrl &url) { m_base = url; }
    QUrl url(const QString &path) const;

    void get(const QString &path, QObject *owner, Done done, Fail fail = Fail());
    void send(const QByteArray &verb, const QString &path, const QJsonObject &body, QObject *owner, Done done = Done(), Fail fail = Fail());
    void post(const QString &path, const QJsonObject &body, QObject *owner, Done done = Done(), Fail fail = Fail()) { send("POST", path, body, owner, done, fail); }
    void uploadFile(const QString &path, const QString &file, QObject *owner, Done done, Fail fail = Fail());
    // Reads an answer line by line as it is written.
    QNetworkReply *stream(const QString &path, const QJsonObject &body, QObject *owner, std::function<void(const QJsonObject &)> line, Fail finished);

signals:
    void failed(const QString &message);

private:
    void handle(QNetworkReply *reply, QObject *owner, Done done, Fail fail);
    QNetworkRequest request(const QString &path) const;
    static QString errorText(QNetworkReply *reply, const QByteArray &body);
    QNetworkAccessManager m_net;
    QUrl m_base;
};

#endif
