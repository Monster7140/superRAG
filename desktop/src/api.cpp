#include "api.h"

#include <QBuffer>
#include <QFile>
#include <QFileInfo>
#include <QHttpMultiPart>
#include <QJsonDocument>
#include <QNetworkProxy>
#include <memory>

Api::Api(QObject *parent) : QObject(parent) {
    m_net.setProxy(QNetworkProxy::NoProxy);  // the server is on this computer
}

QUrl Api::url(const QString &path) const { return QUrl(m_base.toString() + "/api" + path); }

QNetworkRequest Api::request(const QString &path) const {
    QNetworkRequest r(url(path));
    r.setHeader(QNetworkRequest::ContentTypeHeader, "application/json");
    return r;
}

QString Api::errorText(QNetworkReply *reply, const QByteArray &body) {
    const QJsonValue detail = QJsonDocument::fromJson(body).object().value("detail");
    if (detail.isString()) return detail.toString();
    if (reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt() == 0)
        return tr("The SuperRAG server is not running. Restart the app.");
    return tr("The request failed. Check the values and try again.");
}

void Api::handle(QNetworkReply *reply, QObject *owner, Done done, Fail fail) {
    QPointer<QObject> guard(owner);
    connect(reply, &QNetworkReply::finished, this, [=]() {
        reply->deleteLater();
        const QByteArray body = reply->readAll();
        if (!guard) return;
        if (reply->error() != QNetworkReply::NoError) {
            const QString text = errorText(reply, body);
            if (fail) fail(text); else emit failed(text);
            return;
        }
        const QJsonDocument doc = QJsonDocument::fromJson(body);
        if (done) done(doc.isArray() ? QJsonValue(doc.array()) : QJsonValue(doc.object()));
    });
}

void Api::get(const QString &path, QObject *owner, Done done, Fail fail) { handle(m_net.get(request(path)), owner, done, fail); }

void Api::send(const QByteArray &verb, const QString &path, const QJsonObject &body, QObject *owner, Done done, Fail fail) {
    const QByteArray data = QJsonDocument(body).toJson(QJsonDocument::Compact);
    if (verb == "POST") handle(m_net.post(request(path), data), owner, done, fail);
    else if (verb == "DELETE") handle(m_net.deleteResource(request(path)), owner, done, fail);
    else {
        QBuffer *buffer = new QBuffer;
        buffer->setData(data);
        buffer->open(QIODevice::ReadOnly);
        QNetworkReply *r = m_net.sendCustomRequest(request(path), verb, buffer);
        buffer->setParent(r);
        handle(r, owner, done, fail);
    }
}

void Api::uploadFile(const QString &path, const QString &file, QObject *owner, Done done, Fail fail) {
    QHttpMultiPart *multi = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    QFile *f = new QFile(file, multi);
    if (!f->open(QIODevice::ReadOnly)) {
        delete multi;
        emit failed(tr("The file cannot be opened: %1").arg(file));
        return;
    }
    QHttpPart part;
    part.setHeader(QNetworkRequest::ContentTypeHeader, "application/octet-stream");
    part.setHeader(QNetworkRequest::ContentDispositionHeader, "form-data; name=\"file\"; filename=\"examples." + QFileInfo(file).suffix() + "\"");
    part.setBodyDevice(f);
    multi->append(part);
    QNetworkReply *r = m_net.post(QNetworkRequest(url(path)), multi);
    multi->setParent(r);
    handle(r, owner, done, fail);
}

QNetworkReply *Api::stream(const QString &path, const QJsonObject &body, QObject *owner, std::function<void(const QJsonObject &)> line, Fail finished) {
    QNetworkReply *reply = m_net.post(request(path), QJsonDocument(body).toJson(QJsonDocument::Compact));
    QPointer<QObject> guard(owner);
    std::shared_ptr<QByteArray> buffer = std::make_shared<QByteArray>();
    auto read = [=]() {
        if (reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt() != 200) return;
        buffer->append(reply->readAll());
        int end;
        while ((end = buffer->indexOf('\n')) >= 0) {
            const QByteArray one = buffer->left(end);
            buffer->remove(0, end + 1);
            const QJsonObject o = QJsonDocument::fromJson(one).object();
            if (guard && !o.isEmpty()) line(o);
        }
    };
    connect(reply, &QNetworkReply::readyRead, this, read);
    connect(reply, &QNetworkReply::finished, this, [=]() {
        read();
        reply->deleteLater();
        if (guard) finished(reply->error() == QNetworkReply::NoError ? QString() : errorText(reply, reply->readAll()));
    });
    return reply;
}
