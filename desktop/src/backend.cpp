#include "backend.h"

#include <QCoreApplication>
#include <QDir>
#include <QEventLoop>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QNetworkProxy>
#include <QNetworkReply>
#include <QRegularExpression>
#include <QStandardPaths>

#ifdef Q_OS_WIN
#include <windows.h>
#endif

Backend::Backend(QObject *parent) : QObject(parent) {
    m_net.setProxy(QNetworkProxy::NoProxy);
    m_timer.setInterval(400);
    connect(&m_timer, &QTimer::timeout, this, &Backend::check);
    connect(&m_proc, static_cast<void (QProcess::*)(int, QProcess::ExitStatus)>(&QProcess::finished), this, [this](int, QProcess::ExitStatus) {
        if (m_done) return;
        m_done = true;
        m_timer.stop();
        const QString out = QString::fromUtf8(m_proc.readAll()).trimmed();
        emit failed(tr("The SuperRAG server stopped while it was starting.\n\n%1").arg(out.right(1500)));
    });
}

// The folder that holds the "superrag" Python package.
QString Backend::root() {
    const QString env = QString::fromLocal8Bit(qgetenv("SUPERRAG_HOME"));
    if (!env.isEmpty()) return env;
    QDir d(QCoreApplication::applicationDirPath());
    for (int i = 0; i < 5; ++i) {
        if (d.exists("superrag/__main__.py")) return d.absolutePath();
        if (!d.cdUp()) break;
    }
    return QCoreApplication::applicationDirPath();
}

// The bundled Python first, then a virtual environment, then the Python installed on the computer.
QStringList Backend::python() const {
    const QDir d(root());
#ifdef Q_OS_WIN
    const char *own[] = {"python/python.exe", ".venv/Scripts/python.exe", "venv/Scripts/python.exe"};
#else
    const char *own[] = {"python/bin/python3", ".venv/bin/python", "venv/bin/python"};
#endif
    for (const char *p : own)
        if (d.exists(p)) return QStringList() << d.absoluteFilePath(p);
#ifdef Q_OS_WIN
    const QString launcher = QStandardPaths::findExecutable("py");
    if (!launcher.isEmpty()) return QStringList() << launcher << "-3.11";
#endif
    for (const char *name : {"python", "python3"}) {
        const QString p = QStandardPaths::findExecutable(name);
        if (!p.isEmpty()) return QStringList() << p;
    }
    return QStringList();
}

void Backend::start() {
    int port = 8765;
    QFile f(root() + "/data/settings.yaml");
    if (f.open(QIODevice::ReadOnly)) {
        const QRegularExpressionMatch m = QRegularExpression("^server\\.port:\\s*(\\d+)", QRegularExpression::MultilineOption).match(QString::fromUtf8(f.readAll()));
        if (m.hasMatch()) port = m.captured(1).toInt();
    }
    m_url = QUrl(QString("http://127.0.0.1:%1").arg(port));
    m_clock.start();
    check();
    m_timer.start();
}

void Backend::check() {
    if (m_done) return;
    QNetworkReply *r = m_net.get(QNetworkRequest(QUrl(m_url.toString() + "/api/status")));
    connect(r, &QNetworkReply::finished, this, [=]() {
        r->deleteLater();
        if (m_done) return;
        if (QJsonDocument::fromJson(r->readAll()).object().contains("version")) {
            m_done = true;
            m_timer.stop();
            emit ready();
        } else if (!m_started) {
            launch();
        } else if (m_clock.elapsed() > 120000) {
            m_done = true;
            m_timer.stop();
            emit failed(tr("The SuperRAG server did not start within 2 minutes. See data/logs/app.log."));
        }
    });
}

void Backend::launch() {
    m_started = true;
    QStringList cmd = python();
    if (cmd.isEmpty()) {
        m_done = true;
        m_timer.stop();
        emit failed(tr("Python was not found. Keep SuperRAG.exe in the SuperRAG folder, next to the python folder, or install Python 3.11."));
        return;
    }
    const QString exe = cmd.takeFirst();
    m_proc.setWorkingDirectory(root());
    m_proc.setProcessChannelMode(QProcess::MergedChannels);
    QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
    env.insert("PYTHONUTF8", "1");
    m_proc.setProcessEnvironment(env);
#ifdef Q_OS_WIN
    m_proc.setCreateProcessArgumentsModifier([](QProcess::CreateProcessArguments *a) { a->flags |= CREATE_NO_WINDOW; });
#endif
    m_proc.start(exe, cmd << "-m" << "superrag" << "--no-browser");
}

void Backend::stop() {
    if (m_proc.state() == QProcess::NotRunning) return;  // somebody else started the server
    m_done = true;
    QNetworkRequest req(QUrl(m_url.toString() + "/api/shutdown"));
    req.setHeader(QNetworkRequest::ContentTypeHeader, "application/json");
    QNetworkReply *r = m_net.post(req, QByteArray("{}"));
    QEventLoop loop;
    connect(r, &QNetworkReply::finished, &loop, &QEventLoop::quit);
    QTimer::singleShot(3000, &loop, &QEventLoop::quit);
    loop.exec();
    if (!m_proc.waitForFinished(10000)) m_proc.kill();
}
