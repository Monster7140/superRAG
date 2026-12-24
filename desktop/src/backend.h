#ifndef BACKEND_H
#define BACKEND_H

#include <QElapsedTimer>
#include <QNetworkAccessManager>
#include <QProcess>
#include <QTimer>
#include <QUrl>

// Starts the Python server that sits next to this program, or uses one that already runs.
class Backend : public QObject {
    Q_OBJECT
public:
    explicit Backend(QObject *parent = nullptr);
    void start();
    void stop();
    QUrl url() const { return m_url; }
    static QString root();

signals:
    void ready();
    void failed(const QString &message);

private:
    void check();
    void launch();
    QStringList python() const;
    QProcess m_proc;
    QTimer m_timer;
    QElapsedTimer m_clock;
    QNetworkAccessManager m_net;
    QUrl m_url;
    bool m_started = false, m_done = false;
};

#endif
