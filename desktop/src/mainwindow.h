#ifndef MAINWINDOW_H
#define MAINWINDOW_H

#include <QButtonGroup>
#include <QLabel>
#include <QMainWindow>
#include <QProgressBar>
#include <QStackedWidget>
#include <QScrollArea>
#include <QTimer>

#include "api.h"
#include "backend.h"
#include "ui.h"

// A page is told when it becomes visible, and on each tick while it stays visible.
class Page : public QWidget {
    Q_OBJECT
public:
    explicit Page(Api *api) : m_api(api) { setProperty("role", "page"); setAttribute(Qt::WA_StyledBackground); }
    virtual void opened() = 0;
    virtual void tick() {}
    virtual void status(const QJsonObject &) {}
    virtual bool canLeave() { return true; }
signals:
    void go(int page);
    void say(const QString &text);
protected:
    Api *m_api;
};

class MainWindow : public QMainWindow {
    Q_OBJECT
public:
    MainWindow();
    enum { Ask, Data, Tune, Models, Settings };
protected:
    void closeEvent(QCloseEvent *) override;
    void resizeEvent(QResizeEvent *) override;
private:
    void show(int page);
    void refresh();
    void say(const QString &text);
    void placeToast();
    Page *current() const { return static_cast<Page *>(m_stack->currentWidget()); }

    Backend m_backend;
    Api m_api;
    QStackedWidget *m_root, *m_stack;
    QLabel *m_wait, *m_gpuText, *m_ramText, *m_work, *m_toast;
    QProgressBar *m_gpu, *m_ram;
    QButtonGroup *m_nav;
    QTimer m_tick, m_toastTimer;
    bool m_ready = false;
};

#endif
